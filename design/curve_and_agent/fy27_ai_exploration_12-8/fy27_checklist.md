# FY27 plan checklist: does it exist yet?

Deliverables are taken from `design/FY27 Development Plans.md`. Status is as of 2026-12-08.

| # | Deliverable (owner) | Status | Where | Note |
|---|---|---|---|---|
| a | TSO stub: RT energy double auction, Curve objects, PySO-based (Nathan) | **Two versions, toy data only** | `curve_and_agent/tso.py`, `pyso_tso.py`; `economics/pyso_mo.py` is a new 4-line start | The PySO version can't run here (no Egret). Against the installed GitLab PySO it also has a wrong `BasicMarket` import path, no callbacks named in its timing, and a bug at `pyso_tso.py:114` (details in README, section 01). PySO's own multi-market driver `run_tso.py` is also stale, so don't build on it. A job-by-job plan for using PySO is in `pyso_offload.md`. |
| b | DSO stub: aggregate device curves → TSO, price back down, no retail market (Nathan) | **Two competing versions** | `curve_and_agent/dso.py`, `pyso_dso.py` match the plan. `agent_redesign/dso.py` runs a retail market instead. | See diagram 07. |
| c | One shared market state machine for operators and participants (Nathan) | **Three versions, not shared** | `curve_and_agent/market_state_machine.py` (stubs only), `markets/market_object.py` (agents), `agent_redesign/dso.py` | See diagram 06. PySO's `MarketTiming` and state machine are the obvious candidate for the one shared definition, but PySO has no way yet for the DSO or agents to follow its clock (`pyso_offload.md`, diagram 10). |
| d | Light distribution device agents: curve out, control in (Jessica) | **Two versions** | `curve_and_agent/device_agent.py` + `devices/` (heavy, multi-market). `agent_redesign/hvac_agent_stub.py`, `ev_agent_stub.py` (work). | There is no PV, water-heater or battery agent in `agent_redesign` yet. |
| e | Generator (transmission) agents producing supply curves (Jessica) | **Missing** | Only a hard-coded `SupplyCurve` in the demos | |
| f | Simplified / data-driven device models for speed (Jessica) | **Partial** | Physics stubs work. The statistical observer raises `NotImplementedError`. | Rough cost of `agent_redesign` today: about 0.1 s per agent per simulated hour. That is about 15 CPU-minutes per agent per simulated year, before any speed-up. |
| g | Year-long, ≤1 h step demo on the DSO+T 8-node ERCOT model (all) | **Missing** | Only the legacy `examples/capabilities/ercot`, `examples/analysis/dsot` | New examples are 3–5 houses for hours or days, or 50 HVACs with toy curves. |
| h | CST / HELICS federates, Parquet data collection, monitoring (Mitch) | **Missing in the new code** | No HELICS/CST imports in `curve_and_agent` or `agent_redesign`. CST is not in `pixi.toml`. | Everything is in-process Python calls. |
| i | Data service / weather server (Mitch) | **Legacy only + design** | `api/schedule_server.py`, `weather/weather_agent.py`; `design/data_service/README.md` | |
| j | LLM-assisted configuration (Trevor) | **Experimental** | `design/llm/` (skills, a HELICS topology test) | Prompts and JSON only, no TESP code. |
| k | Configuration consistent with DSO+T, e.g. rooftop solar (all) | **Partial** | `agent_redesign` builders read DSO+T config dictionaries (`from_dsot_config`) | No path yet from the 8-node case's asset composition to the agents. |

## Owners

These come from the plan and git history:
- **Trevor Hardy:** lead and plan author, most design docs, LLM configuration.
- **Nathan Gray:** System Operator (TSO/DSO, PySO), most `curve_and_agent` commits.
- **Jessica Kerby:** grid asset agents; all of `agent_redesign`.
- **Mitch Pelton:** execution framework, CST, data collection.
