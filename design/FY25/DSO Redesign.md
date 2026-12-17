# DSO Redesign

**TODO: TDH:** I'm sure there's a paper out there that describes this better than I do which I should read, reference, and use to fill in any important gaps.

The DSO+T study originally conceived the DSO as the combination of three separate entities:

- Distribution System Owner/Operator (DO) - Responsible for the physical assets of the system and maintaining system reliability
- Distribution Market Operator (MO) - Responsible for running the retail market(s) for participating customers in the distribution system
- Load-Serving Entity (LSE) - Responsible for procuring energy from the wholesale market and retailing it to the retail customers in the distribution system.

The DSO implemented in the DSO+T study contained all three of these elements in one simulated legal entity and performed all of their corresponding functions. As part of a broader re-design effort, the TESP development team is planning on implementing a new DSO object that will contain these three sub-objects. We are doing this for the following reasons:

1. The functions performed in the DSO+T study (and many other functions envisioned but not implemented in TESP) are more easily designed and understood when placed in the appropriate part of the DSO.
2. Defining these functions allows variants of the existing study to be implemented more easily and with more clarity. For example, it is possible to model customers on various rate plans to be associated with separate LSEs and markets.
3. Updates, changes and implementation of new models will be more easily estimated and planned as it is clearer how the existing code works and what changes will be required.

This document provides serves as a planning document for the re-design of these higher-level DSO functionality. Under the current DSO+T study all of the DSO functionality is split between code found in "substation.py", "dso_market.py" and "retail_market.py". 

## DSO Components

In further detail, here are the components of the DSO as conceived for this redesign.

### Distribution System Owner/Operator (DO)

The DO is responsible for the maintenance and operation of the physical infrastructure of the distribution system; the DO can be thought of as the "wires company". They are responsible for respairs in cases of emergencies, regular maintenance and upgrades, and maintaining an electrical model of the system that accurately (enough) replicates the physics of its operation. Ideally, activities of the market operator (MO) and load-serving entity (LSE) would be validated by the DO to ensure that they are physically viable and do not compromise the safety of the distribution system. The DO also collects and maintains all the data on the physical state of the system (_e.g._  customer meter readings, voltage managment equipment state, substation equipment state.) 

The existing DSO+T software architecture implemented very few of the DO functionalities, the primary one being data collection on the state of the system. If implemented, it is likely the DO will need its own distribution system model that can be simulated with only GridLAB-D powerflow elements (_i.e._ no "house" or "solar" objects) to represent it's ability to estimate the physical flows and state of the system.

### Load-Serving Entity (LSE)

The primary role of the LSE is to procure energy to meet the demand of its enrolled customers. In the DSO+T study, all energy that was retailed was purchased from the wholesale market but you can imagine cases in which that energy could be purchased from distributed energy resources (DERs). The LSE also determines the tariff structure it uses with its customers which may or may not involve a market mechanism and a market operator (MO). When procurring energy from the wholesale market, it is responsible for interacting with said market in an appropriate manner which may involve estimating loads and forming bids. 

Generally the LSE needs to work with the DO to ensure there is sufficient capacity in the system to support the energy it intends to procure. Additionally, the DO may need more detailed information (per-customer procurement requests or estimates) to validate acceptable behavior of other aspects of the distribution system (_e.g._ voltage management, secondary transformer loading).

The LSE is also responsible for billing customers and will interact with the DO to get meter data necessary to calculate the cost of the procured energy for each customer.

The data collected by the LSE would consist of energy procurement requirements for the customers it serves (_e.g._ customer load estimates, customer bid information), wholesale market interactions (_e.g._ wholesale bids, wholesale clearing prices and quantities) and the price and quantity of the energy actually procured. This data would be collected on a per-customer basis where appropriate.

### Market Operator (MO)

The market operator is responsible for running the retail market, if present. Specifically, they are responsible for running the "utility" half of the market protocol which involves sending and receiving market signals with market participants. The output of the market operator is passed to the LSE for use in interacting with a wholesale market or other energy provider. The LSE is also repsonsible for passing information to the MO to allow it to communicate to market participants the results of their market interactions. The market signals sent to customers may also be validated by the MO through queries to the DO who has access to meter data.

The MO collects all the retail market related data including bids and retail clearing prices and quantities. 

Not all LSEs will require an MO. For example, if an LSE choose a flat-rate volumetric tariff, it would likely choose to estimate customers' load quantity (the amount of energy it needs to procure) without involving a market operation and use this to determine the quantity of energy it must procure.

## Software Implementation

### HELICS federate
The DSO is the only HELICS federate, though it models many entities (_e.g._ DO, LSE, MO, agents). It is arguable the that it is appropriate to represent the DSO and its consituent actors as a single federate and all of the analysis in the Transactive Systems Program has assumed this "total DSO" construct. 

Inclusion of the agents in the DSO federate, though, is much less justifiable. It was discovered in the process of the DSO+T study that each agent, when run by an individual Python interpreter, has a considerable memory footprint due to the necessity to load in the multiple libraries. Testing by Trevor in January 2025 showed that each interpretter loading in just a few libraries used about 30 MB of memory on his Mac. Multiplying this by thousandsa of agents produced a memory footprint that was and is generally untenable. To work around this, the agents are included as objects in the DSO with their HELICS communication managed by DSO itself. Through the use of parallelization libraries in Python ("joblib", in the case of DSO+T), the memory requirements become much more manageable.


### DSO State Machine
Borrow from some ideas from TENT

## Comparison with the Original DSO+T Implementation

This section compares the proposed DO/LSE/MO structure (this document and "Transactive Simulation Entities.md") with how the DSO+T study actually implemented the DSO in [substation.py](../../src/tesp_support/tesp_support/dsot/substation.py), [dso_market.py](../../src/tesp_support/tesp_support/dsot/dso_market.py) and [retail_market.py](../../src/tesp_support/tesp_support/dsot/retail_market.py).

### Original structure in brief

Each DSO+T substation runs as one HELICS federate (`dso_loop` → `inner_substation_loop`). That one process contains:

- `RetailMarket`: collects DER agent bids into buyer curves, clears the retail DA (hourly, 48-hour window) and RT (5-minute) markets against a supply curve, and converts the full-DSO demand curves into the wholesale (AMES) bid format (`curve_aggregator_AMES_RT/DA`).
- `DSOMarket`: converts retail prices to wholesale prices (`retail = wholesale * scale + distribution_charge`), aggregates the substation demand curve, runs a *trial* wholesale clearing against an internal quadratic LMP forecaster, receives the wholesale LMPs and cleared quantities, and builds the supply curve handed back to the retail market. That supply curve can include a congestion ramp and a transformer owning-cost (degradation) adder.
- `Forecasting`, plus one agent object per HVAC, water heater, battery, EV and PV.
- The main loop in `substation.py`, a hard-coded event schedule that sequences retail bidding → DSO bidding → wholesale bidding/clearing → DSO clearing → retail clearing → agent setpoint adjustment, and also handles HELICS I/O, model scaling, forecasting, parallel DA optimization and metrics.

The class names do not line up with the proposed roles: `DSOMarket` is mostly an LSE, `RetailMarket` is an MO that also does part of the LSE's job (wholesale bid formation), and `substation.py` mixes DSO orchestration, DO-style data collection, agent hosting and simulation-only scaffolding.

### Mapping of existing functions to the proposed entities

The "curve_and_agent equivalent" column shows where (if anywhere) the function appears in the redesigned architecture in [curve_and_agent](../../src/tesp_support/tesp_support/curve_and_agent/). That architecture is discussed in its own section below.

| Function | Where it lives today (DSO+T) | Proposed owner | curve_and_agent equivalent | Notes |
|---|---|---|---|---|
| Ingest device and substation measurements (HELICS `topic_map`, `gld_load`) | `substation.py`, `DSOMarket.set_total_load` | DO | Device state: each agent reads its own device through `GridLABDInterface` (F1). Substation load: an EXTERNAL input to `DSOLoadEstimationEngine.update_with_metering()`. | The only DO function DSO+T really implemented. |
| Per-billing-meter bookkeeping (`site_da_meter`, `retail_site` metrics) | `substation.py` | DO (meter data), LSE (billing) | Agent-side `SettlementRecord` (F13), sent to the MO by `submit_reconciliation()`. Nothing on the operator side receives it, and there is no customer billing. | Settlement is not computed in the loop; the substation only initializes GridLAB-D billing parameters (`bill_mode`, `monthly_fee`). |
| Substation capacity (`Q_max`, `DSO_Q_max`) | `RetailMarket.Q_max`, `DSOMarket.DSO_Q_max` | DO | None. A `network_power_limit` constraint "issued by the DSO" is described in `forecasting/constraint_stream.py` but has no source. | A soft number today: `DSO_Q_max` is reset to the retail `Q_max` every hour (and both are reset daily from the reference forecast in no-feeder mode), then grows automatically when bids exceed it, so no physical limit is enforced. |
| Transformer aging / owning-cost adder (`generate_TOC`, `supply_curve`) | `DSOMarket` (parameters in `RetailMarket.TOC_dict`) | DO supplies the cost, LSE/MO applies it | None (degradation is modeled only for batteries, agent-side). | The closest DSO+T came to the "capacity market" idea in the Entities doc. |
| Congestion ramp in the supply curve (`FeederCongPrice`) | `DSOMarket.substation_supply_curve_RT/DA` | DO (constraint) → LSE/MO (price) | None. The `SupplyCurve` docs list "capacity allocations" as an input, but nothing builds them. | A placeholder surcharge, not derived from a network model. |
| Collect and aggregate DER bids | `RetailMarket.curve_aggregator_RT/DA`, called from `substation.py` | MO | `MarketOperator.submit_agent_bid()`, `aggregate_demand()`. Agents use `MarketCommunicationInterface` (F5) over an injected transport. | Agents call market methods directly rather than going through a message interface. |
| Forecast and bid uncontrollable (non-participating) load as a vertical curve | `substation.py` (`load_base`, `uncontrollable_load_bid_da`) → `RetailMarket` | MO (Entities doc) **or** LSE (this doc) | `DSOLoadEstimationEngine` → `MarketOperator.submit_dso_inflexible_bid()`. The demo stubs use a fixed `inflexible_kw`. | Non-participants are bundled into the same retail market as the participants. See the inconsistencies below. curve_and_agent assigns this to "the DSO", a third answer. |
| Retail DA/RT clearing, congestion surcharge | `RetailMarket.clear_market_RT/DA` | MO | `MarketOperator.clear_market()`, with informational/binding iterations. No congestion surcharge; one interval per clearing. | Clean fit. |
| Send cleared prices/quantities to agents; update price forecast | `substation.py` (`inform_bid`, `set_da_cleared_quantity`, `set_price_forecast`) | MO | `MarketOperator.propagate_results()` / `get_agent_clearing()`. The price forecast moves to the agent (`PriceForecastService`, updated by informational clears). | |
| Retail ↔ wholesale price conversion (tariff) | `DSOMarket.retail_rate[_inverse]` | LSE | None. The clearing price reaches agents unchanged. | The tariff is one linear formula shared by everyone. |
| Wholesale price forecasting (trial clearing on quadratic curve) | `DSOMarket.trial_wholesale_clearing`, `set_Pwclear_*` | LSE | None on the operator side. Agents forecast prices themselves (`PriceForecastService`). | An internal procurement-price estimate. |
| Build the supply curve offered to the retail market | `DSOMarket.substation_supply_curve_RT/DA` | LSE (energy) + DO (capacity/aging) | `SupplyCurve` is the data class, but its construction is EXTERNAL ("by the simulation harness"). | This is the natural LSE → MO interface. |
| Form and publish wholesale bids | `RetailMarket.curve_aggregator_AMES_RT/DA`, `substation.py` | LSE | `DSO.submit_to_tso()` / `PySODSO.clear_market()` forward `MarketOperator.aggregate_demand()` to the TSO as a piecewise curve. | Misplaced today: this LSE function sits in the retail market class. |
| Correct the RT bid using measured load (`retail_cleared_quantity_diff_observed`) | `substation.py` | LSE (using DO meter data) | `DSOLoadEstimationEngine.update_with_metering()` (multiplicative correction factor). | A legitimate LSE use of DO data. |
| Receive wholesale LMPs / cleared quantities | `DSOMarket.set_lmp_*`, `set_cleared_q_*` | LSE | `DSO.receive_price()`: evaluates each agent's bid at the TSO price (pass-through, no retail clearing). | |
| Publish setpoints and prices to devices | `substation.py` "Agent adjust" | Agents | Agent F8/F9 via `GridLABDInterface`, the agent's only write point. | Device control done by the DSO federate on the agents' behalf (see "HELICS federate" above). |
| Event schedule / sequencing | `substation.py` main loop | DSO state machine | Three separate timing models: `MarketStateMachine` (operators, bidding → clearing), `MarketObject`/`MarketPhase` + `MarketTimingParams` (agents, 9 phases), and PySO's `BasicMarket`. | See below. |

### Functions that belong to none of the entities

Some of what `substation.py` does is simulation scaffolding rather than behavior of a real-world entity. The redesign should keep it out of the DO/LSE/MO classes:

- **Population scaling.** GridLAB-D models a sample of homes. Retail buyer curves are scaled in place by `number_of_customers * residential_mix / number_of_gld_homes`, and industrial load is added before the DSO sees them; cleared quantities are scaled back down afterwards. This is a modeling device and probably belongs in a "population model" layer between the simulated feeder and the DSO entities.
- **Industrial load** is added as one lump at the DSO level (always the first hour's value, `forecast_load_ind[0]`) and is never a customer of any market. In the new model it would naturally be a separate customer class served by its own LSE.
- **Reference-load (no-feeder) mode**, including the single 5% random forecast error applied to the whole reference profile.
- **joblib parallelism** for the DA optimizations, **profiling** (`timing.csv`), and the **water-heater 1-minute wake-up** that only exists to force HELICS time steps.
- **Metrics.** Today one set of `MetricsStore`s covers everything. The redesign docs already describe which data each entity "collects", which suggests each entity should own its metrics.

### Implications for the DSO state machine

The current schedule is implied by the `tnext_*` variables and the order of `if` blocks in the main loop. Any state machine needs to preserve these constraints:

1. Within a market interval: agent bids → MO aggregation → (LSE scaling/aggregation) → LSE price estimate and supply curve → MO clearing → agent dispatch. Today these run as several sections in one HELICS time step, and the order of the code is what guarantees they happen in sequence.
2. Bids are collected shortly before the interval boundary (RT 30 s early, DA 60 s early) so clearing can happen exactly on the boundary.
3. DA runs hourly on a rolling 48-hour window. The wholesale DA bid is sent once a day at 09:59:30 using window indices 14–37 (the next calendar day), and wholesale DA results come back at 14:00.
4. RT markets start one hour in, after the first DA clearing. Wholesale RT interaction starts at the end of day 1. Until a wholesale RT result arrives, the LSE uses its own trial-cleared price as the LMP (`default_lmp`).

These map onto states such as *collect bids → aggregate → procure/price → clear → dispatch*, with a DA and an RT instance of each.

### Inconsistencies between the two planning documents

These are worth resolving before implementation:

1. **Who estimates non-participating load and forms the wholesale demand curve.**
   - *Transactive Simulation Entities.md* says the MO provides the load estimate and its price sensitivity for the wholesale market, and estimates load itself for non-interactive rates.
   - This document says the MO's output goes to the LSE, which interacts with the wholesale market. It also says an LSE on a flat-rate tariff may have no MO and estimates the load itself.
   - DSO+T splits the work three ways: the substation loop estimates uncontrolled load, `RetailMarket` formats the wholesale bid, and `DSOMarket` does the price conversion.
   - *Recommendation:* give load estimation for non-participants and all wholesale interaction to the LSE, and limit the MO to returning the aggregated demand curve of its own participants. An LSE without an MO then still works.
2. **How many MOs per LSE.** The Entities doc gives every tariff its own MO and LSE (1:1). This document has the LSE choose its tariff and have zero or one MO, and suggests customers on different rate plans could belong to separate LSEs. The DSO+T code has exactly one of each per substation. The intended cardinality (DSO → LSEs → tariffs → MOs) should be stated explicitly.
3. **"The DSO is the only HELICS federate."** In DSO+T each substation's DSO is its own federate (one `dso_loop` per substation). GridLAB-D, the weather agents, the load/industrial players and the transmission/wholesale (AMES/PSST) model are separate federates, and the schedule server is reached over XML-RPC rather than HELICS. The accurate claim is that the DSO federate is the only one that hosts the market entities and the agents.
4. **DO validation.** Both documents describe the DO validating MO/LSE actions with a powerflow model. DSO+T had nothing equivalent. Capacity was a soft, self-expanding limit, and the only physical considerations were the transformer-aging adder and a placeholder congestion ramp. This is entirely new functionality, not a refactor, and should be planned as such.

## Assessment of the curve_and_agent Architecture

[curve_and_agent](../../src/tesp_support/tesp_support/curve_and_agent/) is the FY26 redesign scaffold. Its design is described in [design/curve_and_agent](../curve_and_agent/), including "agent architecture.txt" and the PlantUML sequence diagrams. This section evaluates how well it carries out the DO/LSE/MO vision above. The mapping table's "curve_and_agent equivalent" column gives the function-by-function detail.

### What is there

The architecture is heavily weighted toward the **device agent**:

- About 13,000 of its roughly 15,000 lines implement the agent's F1–F16 functions: device models, preference curves, flexibility ledger, dispatch optimizer, command arbiter, forecasting, settlement and so on.
- The agent follows a sense → decide → act pipeline.
- It has a nine-phase per-market lifecycle (`MarketObject`, `MarketPhase`) and supports multiple market products (`MarketType`: RT/DA energy, regulation, spinning reserve).

The **operator side** is small:

| Component | Role it plays |
|---|---|
| `markets/market_operator.py` `MarketOperator` | Retail market: accepts agent bids and inflexible bids, aggregates demand, intersects it with a `SupplyCurve`, and propagates per-agent results. Supports informational vs. binding iterations. |
| `markets/dso_load_engine.py` `DSOLoadEstimationEngine` | Estimates inflexible load as `total_forecast − flexible_committed + losses − btm_solar`, corrected from substation metering. Submitted to the MO as a vertical bid. |
| `markets/supply_curve.py` `SupplyCurve` | Data class for the procurement cost curve; it is built outside the package. |
| `markets/market_communications.py` `MarketCommunicationInterface` | Agent-side messaging (submit bid / receive clear / submit reconciliation) over an injected transport (in-process, HELICS, REST, ...). |
| `dso.py` / `pyso_dso.py` | Minimal DSO stubs, without a retail market: they use a `MarketOperator` only to aggregate agent bids, forward that curve to the TSO, and evaluate each agent's bid at the TSO price. |
| `tso.py` / `pyso_tso.py` | Wholesale market stubs: reuses `MarketOperator` for curve intersection, or clears with PySO/Egret as a single-bus economic dispatch. |
| `market_state_machine.py` | Operator timing: a dependency-free bidding → clearing cycle that mirrors PySO's `MarketTiming`. |

### How well each entity is represented

**Market Operator: well represented.**
- `AbstractMarketOperator` and `MarketOperator` match the MO description in both planning documents: they receive bids, aggregate, clear and return results.
- Agents only see the MO through the `BidCurve` / `ClearingResult` / `SettlementRecord` data types and a transport-agnostic interface. This is exactly the separation DSO+T lacked, where agents called `RetailMarket` methods directly.
- Informational iterations are a genuine extension beyond DSO+T.
- `tso.py` reuses the same `MarketOperator` class as the wholesale clearing engine, which shows the MO is a generic market-clearing component that can be stacked hierarchically.

Gaps:
- The MO has no participant registry or eligibility check (the Entities doc says the MO "maintains a list of who are its participants").
- `SettlementRecord`s are submitted to the MO, but nothing receives or acts on them.
- Penalty-model parameters are documented as "provided by MO", but the MO has no API to provide them.
- Each `MarketOperator` holds one bid per agent and clears one interval, so the DSO+T-style 48-hour DA window would need 48 instances or a multi-interval extension.

**Load-Serving Entity: present only implicitly, labeled "DSO".** No class or module is named or scoped as an LSE. LSE functions appear under the generic "DSO" label:
- inflexible load estimation (`DSOLoadEstimationEngine`);
- the supply curve, which is "constructed by the DSO from wholesale market data" but only as an EXTERNAL input;
- forwarding aggregate demand to the TSO (`DSO.submit_to_tso`).

Missing LSE functions:
- the tariff (retail ↔ wholesale price conversion);
- any procurement-price forecast on the operator side (price forecasting now lives in each agent);
- building the supply curve offered to the MO;
- wholesale bid formatting;
- customer billing.

The `dso.py` stub is effectively an **LSE without an MO** that passes the real-time wholesale price straight through to its customers. That is a useful configuration in its own right (it is the "LSE may not require an MO" case in this document), but it is not labeled as such.

**Distribution Owner/Operator: not represented.** There is no DO class. DO responsibilities appear only as EXTERNAL inputs documented in docstrings:
- substation SCADA load and the network loss factor (inputs to `DSOLoadEstimationEngine`);
- a `network_power_limit` constraint "issued by the DSO" (`forecasting/constraint_stream.py`).

No capacity limit, transformer model, congestion pricing or bid validation exists, so on this axis curve_and_agent has less than DSO+T (which had the transformer-aging adder and congestion ramp). On the positive side, marking these inputs as EXTERNAL identifies the points where a DO could later connect.

### Where it resolves (or adds to) the open questions

- **Who bids non-participating load.** curve_and_agent gives it to "the DSO", a third answer alongside the Entities doc (MO) and this document (LSE). `dso_load_engine.py` also says "it is the Market Operator's job to ensure sufficient supply is procured", which both planning documents assign to the LSE. Renaming `DSOLoadEstimationEngine` to an LSE component would make it consistent with the recommendation above.
- **MO ↔ inflexible-load feedback.** The design has the MO report `get_total_flexible_committed()` back to the load estimator across informational iterations to avoid double-counting (`sequence_dso_seam.plantuml`). This is a concrete MO → LSE interface that both planning documents only imply.
- **Agents in the DSO federate.** The transport abstraction lets agents run in-process with the MO (as in DSO+T, for memory reasons) or as separate HELICS peers without code changes. This directly addresses the concern in "HELICS federate" above.
- **State machine.** There are now three unreconciled timing models: the two-state operator `MarketStateMachine`, the agents' nine `MarketPhase`s driven by `MarketTimingParams` offsets, and PySO's `BasicMarket`. The DSO state machine still needs to be designed, and these three should be unified first. The DSO+T ordering constraints listed above are not yet expressed in any of them.

### DSO+T capabilities not yet carried forward

These should be tracked so the redesign can still reproduce the DSO+T study: the 48-hour rolling DA window, population scaling and industrial load, retail/wholesale price conversion, wholesale price forecasting (the quadratic LMP forecaster), transformer aging and congestion pricing, wholesale bid formatting (AMES quadratic bids), HELICS wiring and metrics on the operator side, and parallel solving of agent DA optimizations.

### Code-health notes

The scaffold is not currently runnable as a package. These issues are separate from the design itself:

- **Imports.** Absolute (`from markets...`, `from data_types...`), package-qualified (`from tesp_support.tesp_support...`) and relative imports are mixed. As a result, `import tesp_support.curve_and_agent.<module>` fails for the market, simulator and forecasting modules, and running the `dso.py` demo fails on import.
- **Missing names in `market_operator.py`.** It uses `SupplyCurve` and `DSOInflexibleLoadBid` without importing them, while `dso.py` and `tso.py` import both names *from* `market_operator`. They are actually defined in `markets/supply_curve.py` and `data_types.py`.
- **Transport contract.** `MarketCommunicationInterface` calls `transport.submit()` / `transport.receive()`, which `MarketOperator` does not implement, so the in-process transport mode needs an adapter. The demos bypass this by calling `MarketOperator` directly.
- **`MarketOperator.step()`** returns a `(result, per_agent)` tuple although it is typed and documented as returning a dict. It also clears whenever `current_time >= t_clear`, i.e. on every step after that time.
- **Tests.** The [README](../curve_and_agent/README.md) notes that the existing tests verify the code runs, not that the agents behave as intended.

### Summary

curve_and_agent implements the **agent** and the **MO** sides of the vision well. Their interface (bid curves, clearing results, settlement records over an injected transport) is cleaner than anything in DSO+T. The **LSE** exists only implicitly under the "DSO" label, and the **DO** not at all, so the three-entity DSO this document proposes has not been built yet.

Suggested next steps:
1. Add a `DSO` container that composes one DO and one or more (LSE, optional MO) pairs and owns the DSO state machine.
2. Promote `DSOLoadEstimationEngine`, supply-curve construction, the tariff, wholesale bidding and an operator-side price forecast into an explicit `LSE`.
3. Introduce a `DO` that owns metering, capacity/loss models and network constraints. Even a stub would do, as long as it gives the EXTERNAL inputs a concrete source.
4. Unify the timing models before designing the DSO state machine.

