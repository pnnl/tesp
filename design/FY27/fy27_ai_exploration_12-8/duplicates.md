# Same idea, built more than once

This lists each concept that exists in more than one place. "c&a" = `src/tesp_support/tesp_support/curve_and_agent`, "a_r" = `src/tesp_support/tesp_support/agent_redesign`.

| Concept | curve_and_agent | agent_redesign | Elsewhere | Do they agree? |
|---|---|---|---|---|
| **DSO** | `dso.py` (curve intersection) and `pyso_dso.py` (PySO) | `dso.py` (DO + MO + LSE) | `dsot/` (DSO+T) | No. c&a aggregates and forwards to a TSO. a_r clears its own retail market. |
| **TSO** | `tso.py` and `pyso_tso.py` | none | PySO's `EnergyMarket` and `BasicMarket`, plus a multi-market `run_tso.py` that no longer matches them | The two c&a versions are meant to be interchangeable. |
| **Market clearing** | `markets/market_operator.py` (`MarketOperator`) | `mo.py` (`clear_curves`) | PySO + Egret | Three separate clearing engines. |
| **Market timing / state machine** | `MarketPhase` (9 phases, agents) and `market_state_machine.py` (2 states, stubs) | `MarketPhase` in `dso.py` (3 phases, no clock) | PySO `AbstractMarket` / `BasicMarket`: bidding → clearing → idle, plus start and end bookend states | No, but timing is a setting, so merging them would just mean picking one definition (diagram 06). |
| **Device agent** | `device_agent.py` (`DeviceAgent`, 9-phase, multi-market) | `abstractions.py` (`DeviceAgent` chain: Observer → Flexibility → Bidder → Controller → Actuator) | `dsot/*_agent.py` | Same job, different structure. See diagram 05. |
| **HVAC model** | `devices/hvac_model.py` | `hvac_agent_stub.py` | `dsot/hvac_agent.py` (the source of the a_r port) | Both are 2-node thermal (ETP) physics. |
| **EV model** | `devices/ev_charger_model.py` | `ev_agent_stub.py` | `dsot/` EV agent | Both are physics. a_r adds a charge-curve taper. |
| **Preference curve** | `economics/preference_curves.py` | `preference_curve.py` | | Both isoelastic. |
| **Demand bids in the PySO clearing** | `pyso_tso.py`: a fixed load plus "curtailment generators" at segment mid-prices | none | Egret's native price-responsive loads (`p_load`, `p_price`) | Two ways to say the same thing. The native one is simpler and reports each block's served quantity. |
| **Flexibility envelope** | `FlexibilityEnvelope` in `data_types.py` = **one interval** | `FlexibilityEnvelope` = **many intervals** | | Same name, different meaning. Easy to confuse. |
| **Planner** | `economics/planning_optimizer.py` (never called; file currently doesn't parse) | `planner.py` (Pyomo LP; works, optional) | | |
| **Abstract base classes** | `abstractions/` (about 20 ABCs; only some concrete classes use them) | `abstractions.py` (+ `abstractions_map.py` comparing the two) | | a_r adapted a subset. |
| **Inflexible-load estimate** | `markets/dso_load_engine.py` (hard-coded numbers in demos; the DSO stub ignores it and uses `inflexible_kw`) | `lse.py` | `dsot/` | |

## Duplicates inside curve_and_agent alone

- **Two TSO/DSO pairs.** `tso.py`/`dso.py` and `pyso_tso.py`/`pyso_dso.py`.
- **Two market clocks.** Agents use the 9-phase `MarketPhase`; the stubs use the 2-state `MarketStateMachine`.
- **Two GridLAB-D interfaces.** One in `simulators/gridlabd_interface.py`, and a second `GridLABDInterface` in `abstractions/simulator_interface.py`.
- **How the stubs use `MarketOperator`.** The TSO/DSO stubs build a new one every cycle and use it only as a bid book. Its own timing logic is never used.
