# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
# file: planner.py
"""Day-ahead planning over a device's FlexibilityEnvelope.

Per-interval flexibility (Q_min, Q_max and a baseline per hour) assumes every
earlier hour ran at baseline, so the ranges of different hours aren't jointly
feasible: a device cleared at Q_min hour after hour drifts far outside its
comfort band. The planner works from the envelope instead. One LP chooses
both:

- the plan Q_opt[t], traded off between cost and comfort as in DSO+T's DA
  optimization, and
- a box [lo_t, hi_t] around the plan in which every schedule meets every
  limit, including the soft ones (joint feasibility).

::

    minimize  sum_t  w_p * (p_t - p_min) / (p_max - p_min) * q_t * dt_t / q_cap_t   cost
                   + comfort_gain * |y_t - y_ref_t| / y_scale_t                     comfort
                   + violation_penalty * (soft-limit violation)_t / y_scale_t
                   - flexibility_weight * u_t * box_utility_t                        flexibility
    subject to
        q_lo <= lo <= q <= hi <= q_hi
        every limit holds at the worst corner of the box

w_p is the customer's slider (``envelope.price_weight``), which also sets the
comfort band (the soft limits) through the device model. DSO+T's objective
(``dsot/hvac_agent.py`` ``obj_rule``) had the same first two terms, with the
comfort deviation squared and a small quadratic power term; here every term is
linear, so the problem is an LP.

A linear constraint's worst case over a box is at a corner and is itself
linear in lo and hi, which is what keeps the joint feasibility exact and the
problem linear. The flexibility term matters because a price-optimal plan
uses the comfort margin itself (e.g. coasting to the band edge at the peak),
which leaves no box for the market; flexibility_weight trades a little of the
plan's objective for room around it. box_utility_t is the box width as a
fraction of the interval's power range, valued in tiers (the first 10% at 4,
the next 20% at 2, the rest at 1) so every interval gets some width before
any gets a lot; u_t weighs nearer intervals up to twice as much as the last.

Each hour's bid is then anchored at (forecast price p_t, Q_opt[t]) and limited
to the box (``DevicePlan.market_flexibility``), so any combination of hourly
clearings keeps the device within its limits.

The LP is built with Pyomo and solved with the solver PySO uses (the
``PSST_SOLVER`` environment variable, default ``cbc``). If the box from the
combined LP doesn't verify, it is recomputed around the plan by a second LP
(``feasible_box``) in which the plan may only stay as feasible as it is. If a
solve fails, the plan falls back to the baseline and the box to the plan
itself (vertical bids).
"""
from __future__ import annotations

import datetime as dt
import logging
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence

import numpy as np
import pyomo.environ as pyo

from tesp_support.agent_redesign import bid_formulation as bidding
from tesp_support.agent_redesign.abstractions import FlexibilityEnvelope

__all__ = ["DevicePlan", "Planner"]

logger = logging.getLogger(__name__)

_TOL = 1e-6


@dataclass
class DevicePlan:
    """A device's day-ahead plan and the jointly feasible box around it.

    Attributes:
        envelope: The envelope planned over.
        prices: Price forecast used [$/kWh].
        q: Planned average power per interval [kW].
        lo, hi: Jointly feasible range around the plan per interval [kW].
        y: Output at the end of each interval under the plan.
        optimal: False if a solve failed and a fallback was used.
    """
    envelope: FlexibilityEnvelope
    prices: np.ndarray
    q: np.ndarray
    lo: np.ndarray
    hi: np.ndarray
    y: np.ndarray
    optimal: bool

    def market_flexibility(self, tol: float = _TOL) -> List[bidding.Flexibility]:
        """One bidding.Flexibility per interval: the box as the range and the
        plan as the anchor quantity (pair it with the forecast price as the
        reference price)."""
        return [bidding.Flexibility(q_min=float(lo), q_max=float(hi), q_base=float(q),
                                    transactive=bool(hi - lo > tol), q_capacity=float(cap),
                                    start=t0, end=t1)
                for (t0, t1), q, lo, hi, cap in zip(self.envelope.horizon.intervals(), self.q, self.lo,
                                                    self.hi, self.envelope.q_capacity)]

    def quantity_at(self, time: dt.datetime) -> Optional[float]:
        """Planned power for the interval containing a time [kW], or None."""
        for (t0, t1), q in zip(self.envelope.horizon.intervals(), self.q):
            if t0 <= time < t1:
                return float(q)
        return None


class Planner:
    """Plans a device's day-ahead schedule over its envelope and the jointly
    feasible box around it (see the module notes).

    Args:
        comfort_gain: Weight of the normalized comfort deviation (DSO+T: 0.1).
            Relative to the price term, comfort weighs comfort_gain / slider.
        violation_penalty: Weight of normalized soft-limit violations; keeps
            the plan inside the comfort band and departure targets when it can.
        flexibility_weight: Value of room around the plan for the market; 0
            plans for the forecast alone.
        solver: Pyomo solver name; defaults to PSST_SOLVER, then "cbc".
        solver_options: Options passed to the solver.
    """

    # (fraction of the power range, value per unit fraction), filled in order
    TIERS = ((0.1, 4.0), (0.2, 2.0), (0.7, 1.0))

    def __init__(self,
                 comfort_gain: float = 0.1,
                 violation_penalty: float = 10.0,
                 flexibility_weight: float = 0.05,
                 solver: Optional[str] = None,
                 solver_options: Optional[Mapping[str, Any]] = None):
        if min(comfort_gain, violation_penalty, flexibility_weight) < 0.0:
            raise ValueError("comfort_gain, violation_penalty and flexibility_weight must be >= 0")
        self.comfort_gain = float(comfort_gain)
        self.violation_penalty = float(violation_penalty)
        self.flexibility_weight = float(flexibility_weight)
        self.solver = solver or os.environ.get("PSST_SOLVER", "cbc")
        self.solver_options: Dict[str, Any] = dict(solver_options or {})

    def plan(self, envelope: FlexibilityEnvelope, prices: Sequence[float]) -> DevicePlan:
        """Plans the window and the jointly feasible box around the plan."""
        p = np.asarray(prices, dtype=float)
        if len(p) != envelope.n_intervals:
            raise ValueError(f"{len(p)} prices for {envelope.n_intervals} intervals")
        solved = self._plan_lp(envelope, p)
        optimal = solved is not None
        if solved is None:
            logger.warning("planning failed; falling back to the baseline")
            q = np.clip(envelope.q_base, envelope.q_lo, envelope.q_hi)
            box = None
        else:
            q, box = solved[0], solved[1:]
            if not self.box_is_valid(envelope, q, *box):
                logger.info("box from the combined LP didn't verify; recomputing it around the plan")
                box = None
        if box is None:
            box = self.feasible_box(envelope, q)
        if box is None:
            logger.warning("feasible box failed; bidding the plan without flexibility")
            optimal, box = False, (q.copy(), q.copy())
        return DevicePlan(envelope, p, q, box[0], box[1], envelope.outputs(q), optimal)

    @staticmethod
    def box_is_valid(env: FlexibilityEnvelope, q: np.ndarray, lo: np.ndarray, hi: np.ndarray,
                     tol: float = 1e-4) -> bool:
        """Whether every schedule in the box meets every limit the plan meets,
        and violates the others no more than the plan does."""
        M, b = env.constraints(soft=True)
        b = np.maximum(b, M @ q)
        return bool(np.all(lo <= q + tol) and np.all(q <= hi + tol)
                    and np.all(lo >= env.q_lo - tol) and np.all(hi <= env.q_hi + tol)
                    and np.all(env.worst_case(M, lo, hi) <= b + tol * (1.0 + np.abs(b))))

    # ---- the combined LP: plan and box -------------------------------------
    def _plan_lp(self, env: FlexibilityEnvelope,
                 prices: np.ndarray) -> Optional[tuple[np.ndarray, np.ndarray, np.ndarray]]:
        """(q, lo, hi), or None if the solve failed."""
        T = env.n_intervals
        spread = float(prices.max() - prices.min())
        price_norm = (prices - prices.min()) / spread if spread > 0.0 else np.zeros(T)
        cap = np.where(env.q_capacity > _TOL, env.q_capacity, 1.0)
        dt_h = env.dt_h
        span = env.q_hi - env.q_lo
        controllable = [t for t in range(T) if span[t] > _TOL]
        urgency = 1.0 + (T - 1 - np.arange(T)) / max(T - 1, 1)
        y0, G, _, _ = env.affine()
        G_pos, G_neg = np.maximum(G, 0.0), np.maximum(-G, 0.0)
        M, b = env.constraints(soft=False)
        # a physical limit the device can't meet at all (e.g. already above it) is
        # relaxed to the closest it can get
        b = np.maximum(b, -env.worst_case(-M, env.q_lo, env.q_hi) + _TOL)
        M_pos, M_neg = np.maximum(M, 0.0), np.maximum(-M, 0.0)

        m = pyo.ConcreteModel()
        m.T = pyo.RangeSet(0, T - 1)
        m.K = pyo.RangeSet(0, len(self.TIERS) - 1)
        m.q = pyo.Var(m.T, bounds=lambda _, t: (env.q_lo[t], env.q_hi[t]))
        m.lo = pyo.Var(m.T, bounds=lambda _, t: (env.q_lo[t], env.q_hi[t]))
        m.hi = pyo.Var(m.T, bounds=lambda _, t: (env.q_lo[t], env.q_hi[t]))
        m.tier = pyo.Var(m.T, m.K, bounds=lambda _, t, k: (0.0, self.TIERS[k][0]))
        m.dev_up = pyo.Var(m.T, within=pyo.NonNegativeReals)
        m.dev_dn = pyo.Var(m.T, within=pyo.NonNegativeReals)
        m.over = pyo.Var(m.T, within=pyo.NonNegativeReals)
        m.under = pyo.Var(m.T, within=pyo.NonNegativeReals)
        m.cons = pyo.ConstraintList()

        def lin(row, var, upto):
            return sum(row[s] * var[s] for s in range(upto) if row[s] != 0.0)

        for t in range(T):
            m.cons.add(m.lo[t] <= m.q[t])
            m.cons.add(m.q[t] <= m.hi[t])
            if t in controllable:
                m.cons.add(sum(m.tier[t, k] for k in m.K) <= (m.hi[t] - m.lo[t]) / span[t])
            else:
                for k in m.K:
                    m.tier[t, k].fix(0.0)
            if np.isfinite(env.y_ref[t]):
                m.cons.add(y0[t] + lin(G[t], m.q, t + 1) - env.y_ref[t] == m.dev_up[t] - m.dev_dn[t])
            else:
                m.dev_up[t].fix(0.0)
                m.dev_dn[t].fix(0.0)
            # soft limits at the worst corner of the box
            if np.isfinite(env.soft_hi[t]):
                m.cons.add(y0[t] + lin(G_pos[t], m.hi, t + 1) - lin(G_neg[t], m.lo, t + 1)
                           <= env.soft_hi[t] + m.over[t])
            else:
                m.over[t].fix(0.0)
            if np.isfinite(env.soft_lo[t]):
                m.cons.add(y0[t] + lin(G_pos[t], m.lo, t + 1) - lin(G_neg[t], m.hi, t + 1)
                           >= env.soft_lo[t] - m.under[t])
            else:
                m.under[t].fix(0.0)
        for k in range(len(b)):   # physical limits and power cuts at the worst corner
            m.cons.add(lin(M_pos[k], m.hi, T) - lin(M_neg[k], m.lo, T) <= b[k])

        m.obj = pyo.Objective(expr=sum(
            env.price_weight * price_norm[t] * dt_h[t] * m.q[t] / cap[t]
            + (self.comfort_gain * (m.dev_up[t] + m.dev_dn[t])
               + self.violation_penalty * (m.over[t] + m.under[t])) / env.y_scale[t]
            - self.flexibility_weight * urgency[t] * sum(self.TIERS[k][1] * m.tier[t, k] for k in m.K)
            for t in range(T)))
        if not self._solve(m):
            return None
        q, lo, hi = (np.array([pyo.value(v[t]) for t in range(T)]) for v in (m.q, m.lo, m.hi))
        q = np.clip(q, env.q_lo, env.q_hi)
        return q, np.minimum(lo, q), np.maximum(hi, q)

    # ---- the box around a given plan ---------------------------------------
    def feasible_box(self, env: FlexibilityEnvelope,
                     q_plan: Sequence[float]) -> Optional[tuple[np.ndarray, np.ndarray]]:
        """The widest box lo <= q_plan <= hi in which every schedule meets every
        limit the plan meets (and violates the others no more than the plan
        does), or None if the solve failed. Width is valued as in the combined
        LP."""
        T = env.n_intervals
        q_plan = np.clip(np.asarray(q_plan, dtype=float), env.q_lo, env.q_hi)
        span = env.q_hi - env.q_lo
        controllable = [t for t in range(T) if span[t] > _TOL]
        if not controllable:
            return q_plan.copy(), q_plan.copy()
        urgency = 1.0 + (T - 1 - np.arange(T)) / max(T - 1, 1)
        M, b = env.constraints(soft=True)
        b = np.maximum(b, M @ q_plan) + _TOL * (1.0 + np.abs(b))
        M_pos, M_neg = np.maximum(M, 0.0), np.maximum(-M, 0.0)

        m = pyo.ConcreteModel()
        m.T = pyo.RangeSet(0, T - 1)
        m.K = pyo.RangeSet(0, len(self.TIERS) - 1)
        m.lo = pyo.Var(m.T, bounds=lambda _, t: (env.q_lo[t], q_plan[t]))
        m.hi = pyo.Var(m.T, bounds=lambda _, t: (q_plan[t], env.q_hi[t]))
        m.tier = pyo.Var(m.T, m.K, bounds=lambda _, t, k: (0.0, self.TIERS[k][0]))
        m.cons = pyo.ConstraintList()
        for k in range(len(b)):
            terms = ([M_pos[k, s] * m.hi[s] for s in np.flatnonzero(M_pos[k])]
                     + [-M_neg[k, s] * m.lo[s] for s in np.flatnonzero(M_neg[k])])
            if terms:
                m.cons.add(sum(terms) <= b[k])
        for t in range(T):
            if t in controllable:
                m.cons.add(sum(m.tier[t, k] for k in m.K) <= (m.hi[t] - m.lo[t]) / span[t])
            else:
                for k in m.K:
                    m.tier[t, k].fix(0.0)
        m.obj = pyo.Objective(expr=sum(urgency[t] * sum(self.TIERS[k][1] * m.tier[t, k] for k in m.K)
                                       for t in controllable), sense=pyo.maximize)
        if not self._solve(m):
            return None
        lo = np.array([pyo.value(m.lo[t]) for t in range(T)])
        hi = np.array([pyo.value(m.hi[t]) for t in range(T)])
        return np.minimum(lo, q_plan), np.maximum(hi, q_plan)

    def _solve(self, model: pyo.ConcreteModel) -> bool:
        try:
            result = pyo.SolverFactory(self.solver).solve(model, options=self.solver_options,
                                                          load_solutions=False)
        except Exception as err:   # missing solver executable, solver crash
            logger.warning("solver %s failed: %s", self.solver, err)
            return False
        if result.solver.termination_condition != pyo.TerminationCondition.optimal:
            logger.warning("solver %s: %s", self.solver, result.solver.termination_condition)
            return False
        model.solutions.load_from(result)
        return True
