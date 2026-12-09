# Map of the design documents

This shows which documents describe what, and how much to trust each one today.

**Status key:**
- **Current:** matches the FY27 direction.
- **Background:** useful context.
- **Superseded:** an older design that has been replaced.
- **Aspirational:** describes things that were never built.

## Read these first

| Doc | What it is | Describes | Status |
|---|---|---|---|
| `design/FY27 Development Plans.md` | The FY27 goals (Trevor, Oct 2026) | The target | **Current**: the reference |
| `design/NathansHumanDrawings.drawio` | TSO/DSO/LSE sketches (Nathan, Dec 2026) | The target and options | **Current** |
| `src/.../curve_and_agent/notes.md` | What to cut from `curve_and_agent` for FY27 (Nathan) | `curve_and_agent` | **Current** |
| `src/.../agent_redesign/agent_structure.md` | Jessica's agent structure | `agent_redesign` | **Current** |
| `src/.../agent_redesign/dso_structure.md` | Jessica's DSO = DO + MO + LSE with a retail market | `agent_redesign` | **Current for the code**, but conflicts with the plan (retail market) |
| `src/.../agent_redesign/abstractions_vs_curve_and_agent.md` | Which `curve_and_agent` ABCs were adapted, replaced or dropped | Both | **Current** |
| `src/.../agent_redesign/Trevor's Thoughts.md` | Trevor's review of Jessica's design (2 Dec) | `agent_redesign` | **Current**: open review points |
| `design/PySO_and_curve_and_agent.md` | PySO vs `curve_and_agent` gaps; recommends a pluggable clearing engine (Nathan, Oct) | Both | **Current**, but calls `tso.py` "empty", which is out of date. Written from the public GitHub PySO, which lags GitLab. Its PySO claims are re-checked in `pyso_offload.md` section 8 |
| PySO's own docs: `docs/` in the GitLab clone at `/home/gray/git/pyso` (`state_machine_config.md`, `defaults.md`, `restart_design.md`, `pclr.md`, `FederateDesign.svg`, `PySOMarketStates.png`) | How PySO's states, callbacks, defaults, restart and price-responsive loads work | PySO 0.2.8 | **Current**: the authority on PySO |
| `fy27_ai_exploration_12-8/pyso_offload.md` (this folder) | Which market jobs PySO can take over, and what stays ours | PySO and both codebases | **Current** |

## Context and older designs

| Doc | What it is | Describes | Status |
|---|---|---|---|
| `design/FY27_Demonstration_sd.plantuml` | End-to-end FY27 demo sequence | Nothing built yet | **Aspirational** |
| `design/so/` | Generic system-operator class; stub TSO/DSO sequence | PySO, the stubs | **Aspirational** |
| `design/curve_and_agent/*.plantuml`, `README.md`, `agent architecture.txt`, the LLM chat log | FY26 LLM design: F1–F16 functions, 9-phase lifecycle, many markets | `curve_and_agent` | **Background**: mostly more than FY27 needs |
| `design/DSO_redesign/DSO Redesign.md` | DO/MO/LSE split; maps DSO+T to the redesign (Trevor 2025 + Jessica Nov 2026) | dsot, both codebases | **Background**: Jessica's part is current analysis |
| `design/DSO_redesign/*.plantuml` | DA/RT retail iteration, hierarchical markets, dual LSE (Jan 2025) | Old DSO+T | **Superseded** for FY27 |
| `design/Transactive Simulation Entities.md` | Definitions: customer, agent, DO, MO, LSE, curves | Concepts | **Background** |
| `design/Redesign Requirements.md` | v2 goals: usability over performance | General | **Background** |
| `design/agent_redesign/` | 2025 HVAC-agent restructure prototype | dsot + a prototype | **Superseded** (Performance Goals is still useful) |
| `design/mechanism_design/` | Shared state-machine and data-exchange classes | Nothing | **Aspirational**: the origin of the shared state machine idea |
| `design/TENT_coordination/` | Shared resource model layer with TENT | Nothing | **Aspirational** |
| `design/data_service/README.md` | Requirements for a data/weather server | Nothing yet | **Aspirational** |
| `design/execution/README.md` | Standard case setup and running | Nothing | **Aspirational** (stub) |
| `design/llm/` | LLM skills to configure GridLAB-D and wire agents | No TESP code | **Current** (experimental) |
| `design/testing/testing_plan.md` | pytest/flake8/mypy rules for new agents | New agents | **Background** |

## Where the docs contradict each other on the big picture

- **Does the DSO run a retail market?**
  - No: the FY27 plan and the `curve_and_agent` stubs.
  - Yes: `dso_structure.md`, `DSO Redesign.md` and the `agent_redesign` code.
- **Who aggregates the device bids, and who bids the uncontrolled load?**
  - The MO: `Transactive Simulation Entities.md`.
  - The LSE: `DSO Redesign.md`.
  - "The DSO": `curve_and_agent`.
  - Split: `agent_redesign` has the MO aggregate device bids and the LSE bid the inflexible load.
- **How many market phases?** 9 (`curve_and_agent` agents), 2 (`curve_and_agent` stubs), bidding → clearing → idle plus start and end bookend states (PySO), 3 (`agent_redesign`), 5 timed steps (`FY27_Demonstration_sd.plantuml`).
- **Which markets?**
  - RT energy only: the FY27 plan and `notes.md`.
  - DA + RT: `agent_redesign` and `DSO_redesign`.
  - Many products: the `curve_and_agent` design.
- **Which PySO?** `PySO_and_curve_and_agent.md` read the public GitHub copy. The installed one is the GitLab version, which is newer.
- **Who drives the timing?**
  - Each agent steps itself: `curve_and_agent`.
  - The DSO calls the agents: `agent_redesign`.
  - Every agent is its own HELICS federate: the FY27 demo diagram.
