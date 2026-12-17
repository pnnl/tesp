# What could PySO take over?

**Question:** how much of our own market code can we hand to PySO instead of building and maintaining it ourselves?

**Short answer:** PySO can take over the TSO's **clearing**, the **market clock** and **saving/restarting results**. It can also give a **price at each location**, but FY27 doesn't model power flow, so that is upside and not a need. It does **not** collect curves from many agents, add up device curves, or hand each agent its own result. Those stay ours. The biggest catch is that PySO *pulls* a model from a data provider when "bidding" starts, whereas our agents *push* curves during bidding (diagram 09).

**How to read the evidence tags:**
- **[read]** I read the source. File and line are given.
- **[run]** I ran it. Only one thing was run: the import checks.
- **[docs]** PySO's own documentation says so.
- **[inferred]** My reasoning from what I read.

**Nothing about solver behaviour or speed was run.** An attempt to run PySO against Egret was blocked, so everything below is from reading code. Scripts to check the main claims are in `pyso_experiments.py`.

The PySO read here is the installed GitLab copy: `pyso 0.2.8`, commit `04577a5` (`pixi.lock`). A clone of the GitLab repo at `/home/gray/git/pyso` is on `main` at that same commit, and I read its `docs/` and README too. Egret was read from the public PyPI package `gridx-egret`, installed in a scratch environment outside the repo. It may differ from NAERM's `egret-int`, which is the other option PySO's `naerm` extra points to.

---

## 1. What PySO is

- **A solver wrapper.** `EnergyMarket` takes a model from a `DataProvider`, solves it with Egret's unit-commitment, and optionally adds LMPs. [read: `engine.py:181-446`, `parsers/abstract_provider.py`]
- **A state machine.** `AbstractMarket` is built on the `transitions` library. You set `market.current_time` and it moves through the states that time has reached. [read: `marketmodels/market.py:472-499`]
- **A config system.** Markets can be built from a TOML file or dict. Timing, callbacks, saving and restart are all configuration. [read: `basic_market.py` `from_config`, `defaults/basicmarket_defaults.toml`]
- `BasicMarket` is the usual concrete market. `TwoPassMarket` adds a re-solve that caps loads' bids when congestion justifies it. [read]

## 2. Job by job

| Job | What we have today | What PySO has | Verdict |
|---|---|---|---|
| **Clear the market** | `MarketOperator` curve intersection (`curve_and_agent`), `MO.clear_curves` (`agent_redesign`) | Egret LP/UC solve, `engine.py:392` | **Use PySO** for the TSO |
| **A price at each location** | One price for everyone | A price (LMP) per bus. For a relaxed (LP) solve, Egret fills in `lmp` directly (`egret unit_commitment.py:1252-1256`), which is how `pyso_tso.py` uses it | **Optional.** A new capability, but the FY27 plan says power flow isn't modeled, so a single bus is enough this year. It matters only if a network is ever added [inferred] |
| **Demand bids** | `pyso_tso.py` makes a fixed load plus "curtailment generators" at segment mid-prices (`pyso_tso.py:100-118`) | A load with `p_load` (block size) and `p_price` (price). The solver serves between 0 and `p_load` and reports `p_load_shed` and `payment_revenue` (`egret params.py:408-440`, `services.py:173-181`, `unit_commitment.py:1216-1222`). PySO's own code relies on this (`engine.py:526-527`) | **Use the native form.** It is simpler and gives per-block results [read; not run] |
| **Supply offers** | `SupplyCurve` | Generators with piecewise `p_cost` | **Use PySO** (`pyso_tso.py` already does) |
| **Inflexible load** | `DSOInflexibleLoadBid` | A load with no `p_price`, so it is always served | **Use PySO** |
| **Market clock** | Three: 9-phase `MarketObject`, 2-state `MarketStateMachine`, 3-phase `agent_redesign` | `MarketTiming` plus `AbstractMarket` state machine, `market.py:29`, `:501-587`; `market_loop()` at `:714` | **Use PySO's** for the TSO. Others need a way to see it (below). Timing is configurable, but only as a fixed line of states with no overlapping rounds (diagram 06) |
| **Save results** | CSV in `run_case.py` | `local_save` + `publish_results` (`basic_market.py:274`) | **Use PySO** |
| **Restart a long run** | Nothing | Restart manager saves state on leaving the checkpoint state (`market.py:~706`) | **Use PySO**, which helps with the year-long run. **Caution:** it is on by default (`basicmarket_defaults.toml:45`) and `pyso_tso.py` doesn't turn it off, so it will write files |
| **Take curves from many agents** | `submit_agent_bid`, `submit_demand` | Nothing. A `DataProvider` builds the whole model at once | **Ours** |
| **Add up device curves** | The DSO stub | Nothing | **Ours** |
| **Give each agent its own result** | `MarketOperator.get_agent_clearing` evaluates each bid at the price | Per-element results only. One element per agent would be thousands of loads | **Ours** |
| **Tell agents which phase it is** | `MarketObject` per agent | Callbacks are methods of the market object only (`market.py:743-749`). No subscription | **Open question** |

## 3. The pull-versus-push mismatch (diagram 09)

- In `BasicMarket`, entering *bidding* runs `collect_bids`, which asks the data provider for a model at that moment (`basic_market.py:261`). It assumes the bids already exist.
- In our design, the agents submit curves *during* the bidding window.
- The fix is small. Override `collect_bids` to empty the book, and `clear_market` to build the model from the book and then solve. `pyso_tso.py:76-80` already does this.
- But PySO only calls callbacks that the timing list names (`defaults.toml` and `market.py:588-617`). `pyso_tso.py`'s `RT_TIMING` (`:22`) names none, so as written those two methods would never be called. PySO's docs say it outright: "Callbacks are declared, never inferred" (`docs/state_machine_config.md`). [read + docs; not run]

## 4. What I would offload, in order

1. **TSO clearing, using native price-responsive loads.** Smallest change. It only touches `pyso_tso.py`, and it leaves a path to prices per bus. Name the callbacks in the timing, fix the `BasicMarket` import (`pyso.marketmodels.basic_market`), and turn off or direct the restart files.
2. **The TSO's clock.** Use PySO's `MarketTiming` as *the* shared timing table. This addresses the FY27 requirement for one definition, but only once the DSO and agents can see it (diagram 10).
3. **Saving results.** Use `local_save` for TSO output.
4. **Probably not the DSO.** A DSO has no solve to run. A `BasicMarket` can't be built without an engine: `pyso_dso.py:29` passes `market=None`, but the constructor validates through `self.em.configuration` (`basic_market.py:286`, `market.py:324,337`), so I expect it to fail. [read; not run] Whether `AbstractMarket` can run without an engine is a question for the PySO developers.
5. **Not offloaded:** gathering and adding up curves, and giving each agent its own result.

**What this would let us retire** (if the retail market is dropped): `tso.py`, the `MarketOperator` clearing path, `market_state_machine.py`, and the curtailment-generator encoding. `agent_redesign`'s MO and LSE keep their clearing unless the DSO's role changes (diagram 07).

## 5. Questions for the PySO developers

The FY27 plan expects changes to PySO to make it more generic. These would be the asks:

1. **Engine-less markets.** Can a market (or at least the clock) run without an `EnergyMarket`, for DSOs and anything else that only needs the timing?
2. **Observing the clock from outside.** Is there, or could there be, a way for other objects to subscribe to state changes, or read `state` and `next_state_time` safely?
3. **A supported "push" mode.** Should bids arriving during the bidding window be a first-class idea, instead of every user overriding `collect_bids`?
4. **Interval size.** `min_freq` is in minutes (`engine_defaults.toml`). Five minutes works. Anything under a minute doesn't.
5. **Cost at scale.** One TSO solving every five minutes for a year is about 105,000 solves (365 × 288). I haven't measured one. Is Egret's model persistence (`egret_model_persistence`) supported and helpful here?
6. **Which Egret.** PySO's `naerm` and `standard` extras name different Egrets, and neither is installed in the pixi environment (`import egret` fails there). Which one should `pixi.toml` use?
7. **Network data.** Only if a network is ever added: the 8-node ERCOT case would need branches and a mapping of DSOs to buses. What would that data look like on the PySO side?

## 6. What I got wrong earlier, now fixed

- I called PySO's state machine "2 states". It is bidding → clearing → idle, plus start and end bookend states. `market_state_machine.py` copies only the first two.
- I described PySO from comments in `curve_and_agent`. This note is the first time I read PySO itself.

## 7. What PySO's own docs say about participants

- **PySO's intended picture matches ours.** `docs/FederateDesign.svg` shows market *participants* (generators and loads) sending bids to market instances, and getting back commitment, dispatch and price, with a settlement step. I could only extract its text labels, not view the drawing. [docs]
- **None of that exists in the code.** There is no participant class in `src/`. The only mention of "participant" is ERCOT's name for a controllable load in the two-pass market. [read]
- **Nothing on our open questions.** A search of the docs and README for subscribing to state changes, HELICS, federates, or running a market without an engine found nothing. So questions 1 to 3 in section 5 are still open. [docs]
- **The documented extension path is to subclass.** `AbstractMarket` has no abstract methods and "can only drive a timing list whose states declare none. Subclass it." (`docs/state_machine_config.md`). Whether a clock-only subclass needs an engine is still unanswered, because `resolve_output_dir` reads `self.em.configuration` (`market.py:466`). [docs + read]
- **Tests to read next.** `tests/test_markettiming.py`, `test_simplemarket.py` and `test_simplemarket_energymarketonly.py` probably show intended usage. I haven't read them.

Given the first point, the PySO team may already have a participant design in mind, so ask them before building our own participant-side clock.

---

## 8. Re-checking `design/PySO_and_curve_and_agent.md` against the GitLab PySO

That document (Nathan, 29 Oct) says it was written from the **public GitHub** PySO, which lags GitLab. Here is how its PySO claims hold up against the GitLab 0.2.8 source:

| Claim in that document | GitLab 0.2.8 |
|---|---|
| Bids come in only through a `DataProvider` that returns an Egret model, so live Curve objects can't be ingested | **Holds** [read, docs] |
| PySO has no participant-side concept (agents, per-agent results, settlement) | **Holds in the code.** PySO's own drawing, `FederateDesign.svg`, shows participants, but none are implemented [read, docs] |
| Every interval is an Egret solve, with no lightweight path | **Holds.** Cost per solve is unmeasured. That document's benchmark spike (about 8,760 intervals) is still the right test; a five-minute market is about 105,000 a year [read] |
| LMPs come from re-solving with commitments fixed and binaries relaxed | **Holds, with a shortcut.** `pricing_model` does that (`engine.py:464`), but it is skipped when the solve is already relaxed, and Egret supplies LMPs directly from that one LP (`engine.py:~425`, `egret unit_commitment.py:1252`) [read] |
| States are `initialization`, timing states, `finalization`; callbacks `collect_bids`, `clear_market`, `publish_results` | **Holds, with details.** The default timing adds an `idle` state, and callbacks only fire if the timing declares them [read, docs] |
| Demand must be translated to Egret as a price-sensitive load | **Holds, and it is built in.** Egret has `p_price` loads. `pyso_tso.py` doesn't use it (`pyso_tso.py:100-118`) [read] |
| `run_tso.py` has three bugs: `TSO` is abstract yet instantiated; `find_next_market` unpacks pairs from `.keys()`; `market_order` is looked up by market object, not name | **All three are still there** (`run_tso.py:103`, `:113`, `:177`). It also calls `market_timing["states"]`, which doesn't exist, and `update_market()` without its required `event`. It is out of step with the market classes, so don't build on it [read] |
| Network-aware optimization isn't needed this year | **Consistent with the FY27 plan** (no power flow) |

**Where this note differs from that document.** It recommended option C, a pluggable engine that keeps a curve-intersection path, mainly because of per-interval solve cost. This note leans toward handing more to PySO (closer to its option A). Nothing here measures the cost, so that benchmark is what would settle it. The `ClearingEngine` idea and the "ask the PySO developers early" step both still look right.

**Out of date in that document, but not about PySO:** it says `tso.py` is an empty file. It is now a working stub (`curve_and_agent/tso.py`).

---

## 9. Checks you can run

`pyso_experiments.py` (in this folder) has three small tests. **I wrote it but could not run it.** It needs `gridx-egret` and `cbc` in an environment that can also import the pixi packages. What I expect, so a surprise means the above is wrong:

- **E1.** On one bus, the repo's curtailment-generator encoding and the native price-responsive-load encoding give the same price and quantity. A finer split into 10 blocks per segment should move both toward the exact curve intersection.
- **E2.** With three buses and a binding limit on the line to DSO 2, the price at DSO 2's bus is higher than at DSO 1's. With a loose limit, all three prices match.
- **E3.** `market.state` follows `current_time` through bidding and clearing, the callbacks fire once per cycle, and the book is empty when clearing begins unless the participant submits during the bidding state.
