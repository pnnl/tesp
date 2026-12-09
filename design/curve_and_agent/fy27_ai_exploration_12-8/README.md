# FY27 AI Exploration: where things stand

**Snapshot taken 2026-12-08** on branch `v2` at commit `f19f1778`. This was a read-only review: no code or existing documents were changed. Everything here is new.

**Goal:** see quickly how the code works today, and what is broken or missing, without reading 26,000 lines of Python.

## The big picture in seven sentences

1. There are **two separate codebases** for the same idea. `curve_and_agent` was written by an LLM in FY26 and is mid-refactor. `agent_redesign` is Jessica's FY27 work. Neither imports the other.
2. **Nothing runs the FY27 loop end to end.** That loop is generator agents → TSO ← DSO ← device agents, with the price flowing back down. Each codebase has a different part of it.
3. **`curve_and_agent` has the right TSO/DSO shape**, matching the FY27 plan, but only with toy curves. Its real device agents have never been connected to those stubs.
4. **`agent_redesign` has working agents**, but its DSO runs its own retail market (DO + MO + LSE) and has no TSO. The wholesale price comes from the LSE's own forecast curve.
5. **Several concepts are built two or three times**, and the copies don't agree: DSO, TSO, market clearing, market timing, device agent, HVAC/EV models.
6. **PySO can take over the TSO's clearing and clock, but not the agent side.** It does not collect curves from agents, add them up, or give each agent a result. The `pyso_tso.py` and `pyso_dso.py` wrappers don't match the installed PySO, so none of this works yet (diagrams 08 to 10).
7. **Not started anywhere:** generator agents, a year-long 8-node ERCOT run, HELICS/CST federates (everything is in-process Python calls), a weather/data server, and fast data-driven agent models.

## How to read the diagrams

| Color | Meaning |
|---|---|
| Blue | FY27 target, from the plan |
| Green | Works |
| Yellow | Partly works, a stand-in, or toy data only |
| Red | Exists, but doesn't run or is never reached |
| Red dashed outline | Missing |
| Grey | Not needed for FY27 (per `curve_and_agent/notes.md`), or never used |

Status is about the **design and logic**. It ignores the fact that `curve_and_agent` currently fails to import because the refactor is unfinished. That single fact is recorded in diagram 01 and nowhere else.

Each `.drawio` file can be edited. The `png/` folder holds renders of each one.

---

## 01. What code exists, and does it run?
![](png/01_landscape.png)

- `curve_and_agent` **worked before the refactor**: all 521 tests passed at commit `9031b94a`. In the current tree none of its tests can even load.
- `agent_redesign` **works**: 128 of 129 tests pass, and `examples/capabilities/agent_redesign/run_case.py` runs (3 houses for 6 hours takes about 4 s).
- `agent_redesign` copied ideas from `curve_and_agent` and copied code from the old DSO+T code (`tesp_support/dsot`). It imports neither.
- PySO is installed from the GitLab repo (0.2.8, commit `04577a5`), but its solver layer Egret is not, so the PySO TSO can't run here. Reading the installed PySO source shows the repo's wrappers are also out of step with it:
  - `pyso_tso.py` and `pyso_dso.py` import `BasicMarket` from `pyso.marketmodels.market`. In this PySO version it lives in `pyso.marketmodels.basic_market`.
  - This PySO only fires the callbacks a market's timing list names (`on_enter = "collect_bids"`). The `RT_TIMING` in `pyso_tso.py` names none, so `collect_bids` and `clear_market` would never run. (From reading the code; it can't be run without Egret.)
  - `pyso_tso.py:114` calls `itertools.pairwise` with two arguments, which would fail even with Egret.
  - `pyso_dso.py:29` builds a `BasicMarket` with `market=None`, but its constructor reads the engine's configuration while validating. I expect it to fail. (From reading the code; not run.)

## 02. FY27 target vs. what each codebase has today (the key diagram)
![](png/02_fy27_target_vs_today.png)

Read across each row:

- **Generator agents:** missing in both. `curve_and_agent` uses one hard-coded supply curve.
- **TSO:**
  - `curve_and_agent` has a stub that clears toy curves. Its PySO version is untested.
  - `agent_redesign` has none.
- **DSO:**
  - The `curve_and_agent` stub does what the plan says (aggregate and forward).
  - The `agent_redesign` DSO works, but does something different: it clears its own retail market.
- **Device agents:**
  - `curve_and_agent` agents work alone but are never connected to the DSO stub.
  - `agent_redesign` agents work.
- **The missing arrows are the real gap:**
  - `curve_and_agent` has no link from device agents to the DSO.
  - `agent_redesign` has no link from the DSO to a TSO in either direction. The LSE's wholesale bid is only recorded in results, and `lse.set_lmp_rt()` is never called.

## 03. agent_redesign: one 5-minute cycle
![](png/03_agent_redesign_cycle.png)

- This has the same shape as the second sketch in `design/NathansHumanDrawings.drawio`: MO, LSE, DO and device agents.
- Step ④ is the stand-in. There is no TSO, so the LSE uses its own quadratic price forecast. `run_case.py:32` says this outright.
- Step ⑧ goes nowhere. The wholesale bid is built (`dso.py:341`) and only stored in the results.
- The real-time loop depends on the hourly day-ahead loop, because RT bids take their reference price from the DA bid. That makes it the expensive part when you want "RT only, fast".

## 04. curve_and_agent: two pieces that were never joined
![](png/04_curve_and_agent_islands.png)

- **Piece A** is the device-agent demos. Real `DeviceAgent`s bid into a bare `MarketOperator` with a fixed supply curve and a mock GridLAB-D (a Python dict).
- **Piece B** is the TSO/DSO stubs. The only "agents" are `DummyAgent`s with fixed curves (`examples/capabilities/curve_and_agent/example_rt_market.py:19`).
- No code connects A to B.

## 05. Inside one device agent: the two versions
![](png/05_inside_device_agent.png)

- `curve_and_agent` was built for many markets at once: a flexibility ledger, a command arbiter, a dispatch optimizer and a planning optimizer. `notes.md` drops most of that for FY27, and the planner is created (`device_agent.py:153`) but never called.
- In `curve_and_agent`, the "price → setpoint" step exists but is **skipped** by the main `step()` loop. Only the hand-scripted demos reach it.
- `agent_redesign` has the five steps FY27 needs (observe, flexibility, bid, control, actuate). Both its device models are physics-based, and the "statistical" version raises `NotImplementedError` (`hvac_agent_stub.py:1731`).

## 06. Market timing: how each design divides up the time
![](png/06_market_timing.png)

- The FY27 plan asks for **one** shared state machine for operators and participants. There are three today, plus a fourth sequence in `design/FY27_Demonstration_sd.plantuml`.
- **`curve_and_agent` agents have 9 phases, but only 5 take time** (ACTIVE, NEGOTIATION, LEAD, DELIVERY, RECONCILE). INACTIVE is before the window and EXPIRED is after it. ASSESSMENT and DELIVERY LEAD are instant steps at the moment of clearing.
- **PySO's timing is configurable.** You set the state names, their order, when each starts, and a function to run on entering or leaving each one. A state can last zero time. PySO can't run overlapping rounds, loop back (for example from ASSESSMENT to ACTIVE), or count backwards from clearing. The `curve_and_agent` agent lifecycle uses all three, so it could be listed in PySO but not run as it works today.
- `agent_redesign` has no clock: its DSO calls open → clear → dispatch back to back.

## 07. Open question: what does the DSO do in FY27?
![](png/07_dso_options.png)

- **A.** The DSO only aggregates. This is the plan, and `curve_and_agent` builds it.
- **B.** The DSO runs a retail market. This is `agent_redesign`, and it works.
- **C.** A merge of the two. This is Nathan's third sketch, and nothing builds it yet.
- The docs disagree as well. See `docs_map.md` and the note at the bottom of the diagram.
- The diagram lays out the choice and doesn't make it.

---

## PySO: how much of our market code can it replace?

Full write-up: [`pyso_offload.md`](pyso_offload.md). It is based on reading the installed GitLab PySO (0.2.8) and its docs. Nothing about PySO's solver behaviour or speed has been run yet.

`design/PySO_and_curve_and_agent.md` was written from the public GitHub PySO, which lags GitLab. Section 8 of `pyso_offload.md` re-checks it: its PySO claims mostly hold, and the three `run_tso.py` bugs it reports are still in the GitLab version.

## 08. Which market jobs can PySO take over?
![](png/08_pyso_jobs.png)

- **Use PySO for:** clearing the TSO's market, demand bids as native price-responsive loads, the market clock, and saving or restarting results. A price at each location (LMP) is also available, but FY27 doesn't model power flow, so a single bus is enough this year.
- **Keep ours:** taking curves from many agents, adding up device curves, and giving each agent its own result.

## 09. The one mismatch: PySO pulls bids, our agents push them
![](png/09_pull_vs_push.png)

- When PySO enters "bidding" it builds its model straight away, before any agent has bid. Our agents submit during the window.
- The fix is two overridden callbacks, which `pyso_tso.py` already attempts. But PySO only calls callbacks that the timing list names, and ours names none.

## 10. The FY27 loop with PySO doing the clearing
![](png/10_fy27_loop_on_pyso.png)

- One option for the TSO. Green is PySO's. Yellow is what we would write.
- The open problem is the clock: PySO gives it to the market object only, so the DSO and agents have no way to follow it yet.
- PySO's own design drawing (`FederateDesign.svg`) shows market participants sending bids to markets, but no participant code exists. Ask the PySO team before building our own version.

---

## Reference tables (in this folder)

- [`pyso_offload.md`](pyso_offload.md) is the PySO job-by-job table, a suggested order, and questions for the PySO developers.
- [`pyso_experiments.py`](pyso_experiments.py) has three checks of its claims. **Written but not yet run.**
- [`duplicates.md`](duplicates.md) lists every concept that is built more than once, and where.
- [`fy27_checklist.md`](fy27_checklist.md) checks each FY27 deliverable for whether it exists and where.
- [`docs_map.md`](docs_map.md) says which design doc describes what, and whether it is still current.

## How this was checked

- **Tests:**
  - `curve_and_agent`: run on both the pre-refactor snapshot (`9031b94a`, 521 passed) and the current tree (nothing loads).
  - `agent_redesign`: run from a copy (128/129 passed; the failure is a test-assertion detail in `test_planner.py`).
- **Examples:** run from copies in `/tmp`. The `curve_and_agent` examples were run on the pre-refactor snapshot.
- **Data flows:** traced in the code. Each claim that something is "never called" or "not connected" was checked with a search across `src/` and `examples/`.
- **PySO:** read from the installed GitLab copy in the pixi environment, and from a clone of the GitLab repo at `/home/gray/git/pyso` (same commit) including its `docs/`. Before this was checked, statements about PySO came from comments in `curve_and_agent`, not from PySO's source.
- **Documents:** were treated as claims, not facts. Where a doc and the code disagree, the diagrams follow the code.
