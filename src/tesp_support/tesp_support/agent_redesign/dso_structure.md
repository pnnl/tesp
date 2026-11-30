# What is the DSO?

In DSO+T the DSO was one simulated entity spread across `substation.py`, `dso_market.py` and `retail_market.py`. Following the [DSO Redesign](../../../../design/DSO_redesign/DSO%20Redesign.md), the redesign splits it into three entities, each in its own module:

Module | Entity | Class | In one line
-- | -- | -- | --
`do.py` | Distribution System Owner/Operator (DO) | `DistributionSystemOperator` | Owns the wires: metering, capacity, and the price the physical system adds to delivery.
`mo.py` | Distribution Market Operator (MO) | `DistributionMarketOperator` | Runs the retail market: collects bids, clears them, reports results.
`lse.py` | Load-Serving Entity (LSE) | `LoadServingEntity` | The retailer: prices energy, bids the load nobody else bids, procures from the wholesale market, bills customers.

*There is no class for the DSO as a whole yet. A script (for now [run_case.py](../../../../examples/capabilities/agent_redesign/run_case.py)) creates the three entities and calls them in order, the job `substation.py` did in DSO+T.*

The device agents (`hvac_agent_stub.py`, `ev_agent_stub.py`) and the bid scripts (`preference_curve.py`, `bid_formulation.py`) are described in [agent_structure.md](agent_structure.md). The only thing the DSO entities need from them is a bid in the `bid_formulation` format.


## How the pieces connect

### Dependencies

```
bid_formulation.py  <--  mo.py  <--  lse.py  -->  do.py
        ^                                            (no imports from the others)
        |
device agents
```

* `mo.py` depends only on `bid_formulation` (to validate and evaluate bids). It defines the market data types: `DemandCurve`, `SupplyCurve`, `ClearingResult`, `ClearingType`, and the intersection routine `clear_curves`.
* `lse.py` uses those types and reads the DO's capacity and network price adder.
* `do.py` imports nothing from the other two. The DO doesn't trade.
* No entity holds a reference to another. They exchange data objects, so each can be tested alone and later moved behind a message interface (HELICS or in-process) without changing its logic.

### Data flow for one market interval

```
                 bids [[Q, P], ...]
 device agents  ------------------->  MO  <------------------  LSE: inflexible load (vertical bid)
                                       |
                        demand curve   |  MO.demand_curve_rt()
                                       v
                                      LSE  trial-clears against its wholesale price forecast
                                       |
             DO.network_price_adder()  |  LSE.supply_curve_rt(DO)
             DO.capacity_kw            v
                                      MO   clear_rt(supply) -> cleared price
                                       |
 device agents  <-------------------  cleared price  -> agent.clear_rt(price) -> setpoints
                                       |
                                      LSE  wholesale bid (corrected with DO metering) -> wholesale market
                                      DO   meters the interval -> LSE bills it
```

The interfaces between entities:

From | To | What | Type
-- | -- | -- | --
Device agent | MO | Bid for the interval (RT) or each hour of the window (DA) | `bid_formulation.Bid`
LSE | MO | Inflexible (non-bidding) load | kW per interval
MO | LSE | Aggregated retail demand | `DemandCurve`
DO | LSE | Capacity, supply limit, network price adder | floats and an array
LSE | MO | Supply offered for the interval | `SupplyCurve`
MO | device agent | Cleared price (agents convert it to setpoints themselves) | `ClearingResult.price`
DO | LSE | Measured load and per-meter energy | kW, kWh by meter
LSE | wholesale market | RT and DA bids | `WholesaleBid` / DSO+T `rt_bid` / `da_bid` payloads
wholesale market | LSE | LMPs and cleared quantities | HELICS callbacks `set_lmp_*`, `set_cleared_q_*`


## Shared market types (`mo.py`)

Type | Meaning
-- | --
`DemandCurve` | Aggregated demand sampled on a decreasing price grid. Flat beyond the ends of the grid.
`SupplyCurve` | Quantities from 0 to the supply limit with non-decreasing prices, plus `capacity_kw` (above it the result is CONGESTED) and `base_price` (the congestion surcharge is measured from it). Validated on construction.
`ClearingResult` | Start time, cleared price and quantity, `ClearingType`, congestion surcharge.
`ClearingType` | `UNCONGESTED = 0`, `CONGESTED = 1`, `FAILURE = 2`, the same values as DSO+T `MarketClearingType`.

### Clearing (`clear_curves`)

One routine serves both the MO's retail clearing and the LSE's trial clearing, which DSO+T implemented separately (`RetailMarket.clear_market` and `DSOMarket.trial_wholesale_clearing`).

1. Evaluate the supply price at the demand quantity at every grid price.
2. Walk the grid from the highest price down and find where the demand price first falls to the supply price. Interpolate linearly between the two grid points.
3. Because demand is flat outside the grid, a vertical (inflexible-only) demand clears at the supply price at that quantity. DSO+T needed a separate branch for this case.
4. If demand crosses the supply limit before the prices meet, the quantity is the limit and the result is flagged as limited (the MO reports CONGESTED).


## Distribution System Owner/Operator (`do.py`)

*The wires company: it owns the physical system and its data, and doesn't trade.*

Function | Method(s) | DSO+T origin
-- | -- | --
Substation and industrial load measurements | `set_substation_load`, `set_industrial_load` (HELICS callbacks; strings parsed as VA) | `DSOMarket.set_total_load`, `set_ref_load`, `set_ind_load`
Rolling mean of measured load | `sample_substation_load` (once per RT interval), `substation_load_mean_kw` | `gld_load` list in `substation.py` (11 samples)
Billing meters | `register_meter`, `read_meter`, `reset_energy`, `participating_meters` | `site_agent`, `site_da_*` bookkeeping
Capacity and loading limit | `capacity_kw`, `set_capacity`, `supply_limit_kw` (= capacity × `max_pu_loading`) | `RetailMarket.Q_max`, `maxPuLoading`, `DSOMarket.DSO_Q_max`
Schedule validation (capacity only) | `check_capacity`, `validate_schedule` | none (new)
Network price adder | `network_price_adder(quantities)` | `DSOMarket.supply_curve` (transformer adder), congestion ramp in `substation_supply_curve_*`
Transformer aging | `TransformerParameters`, `owning_cost_per_hour`, `aging_factor_per_hour` | `RetailMarket.TOC_dict`, `DSOMarket.generate_TOC`, `Feqa_T`
Population scaling | `PopulationModel` (`scale`, `has_feeders`, `to_modeled`) | `scale = customers × residential mix / GLD homes` in `substation.py`

### Network price adder

The price the physical system adds to each kWh delivered, as a function of quantity:

Setting | Adder
-- | --
`transformer_degradation=False` | Congestion ramp: `congestion_price × max(0, q − capacity)`.
`transformer_degradation=True`, `transformer_pricing="average"` (**default, DSO+T**) | Transformer owning cost per hour ÷ delivered kW.
`transformer_degradation=True`, `transformer_pricing="marginal"` | Extra owning cost per hour per extra kW. The economically consistent supply price; roughly 10× the average near rated load.

The transformer model integrates a whole operating period per loading level, so the DO builds the adder table once over [0, `max_pu_loading`] (vectorized) and interpolates. The table is forced to be non-decreasing; with the DSO+T parameters, the average cost dips by about 1e-4 $/kWh below ~0.2 pu.

### Population scaling

Population scaling is simulation scaffolding, not a DO function. It lives in `do.py` because the DO is the entity that knows how the modeled system relates to the real one. Only a sample of homes is simulated, and each stands for `scale` real customers. The scale is applied as the **weight** of each modeled participant's bid in the MO (`default_weight`), not by rescaling the aggregated curve in place as DSO+T did. Without feeders (reference-load mode) the scale is 1.


## Distribution Market Operator (`mo.py`)

*Runs the retail market. It never sets prices itself; the wholesale market and the physical system reach it only through the LSE's supply curve.*

Function | Method(s) | DSO+T origin
-- | -- | --
Participant registry and weights | `register`, `unregister`, `participants` | none (new; the Entities doc says the MO keeps the participant list)
Open a market | `open_rt(start)`, `open_da(window_start)` | `clean_bids_RT`, `clean_bids_DA`
Collect bids | `submit_bid_rt`, `submit_bids_da` (validated; any number of points) | `curve_aggregator_RT/DA('Buyer', ...)`
Collect inflexible load | `submit_inflexible_rt`, `submit_inflexible_da` | uncontrollable-load vertical bid in `substation.py`
Aggregate demand | `demand_curve_rt`, `demand_curves_da` | `Curve.curve_aggregator`
Clear | `clear_rt(supply)`, `clear_da(supplies)` | `clear_market`, `clear_market_RT/DA`
Per-device results | `cleared_quantity_rt`, `cleared_quantities_da` | `inform_bid`, `set_da_cleared_quantity`
Flexible load committed | `cleared_flexible_kw` | none (lets the LSE avoid double-counting)
Retail price forecast | `price_forecast` (`RetailPriceForecast`), updated by `clear_da` | `Forecasting.set_retail_price_forecast`
Aggregation price range | `price_grid`, `update_price_range` | `update_price_CA` (`U/L_price_cap_CA`)

Rules the MO enforces: only registered participants may bid; bids are only accepted while a market is open; a DA submission must have one bid (or quantity) per window hour; every bid must have non-decreasing Q and non-increasing P.

After each DA clearing, every hour of the old price forecast moves toward the new cleared price by `0.2 / sqrt(k)`, with k counting down from 48 to 1. The forecast is then shifted one hour (DSO+T's smoothing), and the aggregation grid is narrowed to the forecast range widened by its spread on each side.


## Load-Serving Entity (`lse.py`)

*The retailer: prices energy for its customers and procures it.*

Function | Class / method(s) | DSO+T origin
-- | -- | --
Tariff | `Tariff.retail`, `Tariff.wholesale` (`retail = wholesale × energy_scale + distribution_charge`) | `DSOMarket.retail_rate`, `retail_rate_inverse`
Wholesale price forecast | `WholesalePriceForecaster` (`P = a·Q² + b·Q + c`, 7×24 coefficients, ERCOT 2016 fallback) | `DSOMarket.curve_a/b/c`, `update_wholesale_node_curve`
Trial clearing | `trial_clear_rt`, `trial_clear_da` | `trial_wholesale_clearing`, `set_Pwclear_RT/DA`
Inflexible load estimate | `InflexibleLoadEstimator` (`estimate_da`, `next_rt`, reference mode) | uncontrollable load in `substation.py` (`load_base`, `load_diff`)
Industrial load | `set_industrial_load_forecast`, `industrial_da_kw`, `industrial_rt_kw` | `set_ind_load_da`, `forecast_load_ind`
Supply curve for the MO | `supply_curve`, `supply_curve_rt`, `supply_curves_da` | `substation_supply_curve_RT/DA`
Time-of-use rate | `rate="TOU"` with a `tou_price(time)` function | `rate == 'TOU'` (schedule-server price)
Wholesale bids | `quadratic_wholesale_bid`, `wholesale_bid_rt`, `wholesale_bid_da` | `curve_aggregator_AMES_RT/DA`, `convert_2_AMES_quadratic_BID`
RT bid correction | `wholesale_bid_rt(measured_kw=...)` | `retail_cleared_quantity_diff_observed`
DA bid quantity correction | `da_quantity_correction` hook | `Forecasting.correcting_Q_forecast_10_AM`
Wholesale results | `set_lmp_rt/da`, `set_cleared_q_rt/da` (HELICS callbacks) | `DSOMarket.set_lmp_*`, `set_cleared_q_*`
Billing | `settle(energy_by_meter, price)`, `bills` | none (new; DSO+T settled in post-processing)

### Pricing an interval

1. **Trial clearing.** Before any wholesale RT result exists, the full-DSO retail demand (converted to wholesale prices with the tariff) is cleared against the wholesale forecast curve. The price is kept as `default_lmp`. Once wholesale results arrive, `price_source` decides: `"curve"` (DSO+T) prices the wholesale-cleared quantity on the forecast curve; `"lmp"` uses the LMP itself.
2. **Supply curve.** Price = retail energy price (tariff on the trial price, or the TOU price) + the DO's `network_price_adder`, capped at the retail price cap, from 0 to the DO's supply limit. `capacity_kw` and `base_price` let the MO report congestion and its surcharge.

### Inflexible load

The LSE bids, as vertical demand, the load that doesn't bid itself: the baselines of non-participating devices, other loads (e.g. ZIP loads), minus uncontrolled generation (e.g. PV), plus industrial load. It is kept per billing meter when meter ids are given.

* **DA:** one value per window hour (`estimate_da`).
* **RT:** starts at the first window hour and moves 1/12 of the way to the next hour's value at every RT interval (`next_rt`), DSO+T's smoothing of the hourly steps.
* **Reference-load mode** (no feeders): rolls the reference profile by one hour and applies one normally distributed error to every hour, as DSO+T did.

### Wholesale bids

* **RT:** the retail demand is shifted by the error of the last retail clearing (`retail_cleared − measured − industrial`), truncated at the DO's supply limit, converted to wholesale prices, and fitted to the AMES quadratic format (an unresponsive quantity plus a responsive block).
* **DA:** at the 10:00 window the LSE sends the 24 window hours that fall on the next calendar day (indices 14–37, computed from the window start). DA bids are unresponsive, as in DSO+T.


## A market cycle

The order below is what `substation.py` did, without HELICS timing. [run_case.py](../../../../examples/capabilities/agent_redesign/run_case.py) implements it.

```python
do  = DistributionSystemOperator.from_dsot_config("Substation_1", dso_cfg, retail_cfg, site_agents)
mo  = DistributionMarketOperator.from_dsot_config("Retail_1", retail_cfg, default_weight=do.population.scale)
lse = LoadServingEntity.from_dsot_config("LSE_1", dso_cfg, retail_cfg)
for agent in agents:
    mo.register(agent.name, meter_id=...)

# every hour: day-ahead (48-hour window)
mo.open_da(t)
for agent in agents:
    mo.submit_bids_da(agent.name, agent.formulate_bid_da(t, ..., mo.price_forecast.forecast))
mo.submit_inflexible_da("other_load", lse.inflexible.estimate_da(loads=...), weight=do.population.scale)
demands = mo.demand_curves_da()
lse.trial_clear_da(demands, t, do.capacity_kw)
results = mo.clear_da(lse.supply_curves_da(do, t))       # also updates mo.price_forecast
if t.hour == 10:
    da_bid = lse.wholesale_bid_da(demands, [r.quantity for r in results], t, do.supply_limit_kw)

# every 5 minutes: real time
mo.open_rt(t)
for agent in agents:
    mo.submit_bid_rt(agent.name, agent.formulate_bid_rt(t, ...))
mo.submit_inflexible_rt("other_load", lse.inflexible.next_rt(), weight=do.population.scale)
demand = mo.demand_curve_rt()
lse.trial_clear_rt(demand, t, do.capacity_kw)
result = mo.clear_rt(lse.supply_curve_rt(do, t))
for agent in agents:
    agent.clear_rt(result.price)                          # cleared price -> setpoints
rt_bid = lse.wholesale_bid_rt(demand, result.quantity,
                              measured_kw=do.substation_load_mean_kw * do.population.scale,
                              limit_kw=do.supply_limit_kw)

# after the interval: meter and bill it
do.read_meter(meter_id, kw, hours)   # for each meter
do.set_substation_load(total_kw); do.sample_substation_load()
lse.settle(do.reset_energy(), result.price)
```


## Configuration

Each entity has a `from_dsot_config` constructor that reads the DSO+T agent dictionary (`config['markets']['DSO_<n>']`, `config['markets']['Retail_<n>']`, `config['site_agent']`).

Entity | DSO config keys | Retail config keys
-- | -- | --
DO | `transformer_degradation`, `number_of_customers`, `RCI_customer_count_mix`, `number_of_gld_homes`; **new, optional:** `transformer_pricing` (`"average"` default, `"marginal"`), `congestion_price` (default 1e-7 $/kWh per kW, DSO+T `FeederCongPrice`) | `Q_max`, `maxPuLoading`, the `TOC_dict` keys (`P_Rated`, `BP`, `toc_A`, ...)
MO | none | `pricecap`, `num_samples`, `windowLength`
LSE | `dso_retail_scaling`, `distribution_charge_rate`, `quadratic`, `curve_a/b/c`, `DSO_Q_max`, `pricecap`, `rate` | `pricecap`, `num_samples`, `windowLength`

The LSE's `from_dsot_config` also takes `with_market` and `price_sensitive_load`. If either is False, RT wholesale bids are fully unresponsive, matching DSO+T's base case.


# Redesign Decisions

### Deliberate differences from DSO+T
These change results on purpose, so a regression run won't match DSO+T exactly.

* **Bids with any number of points.** Every bid is evaluated on the MO's price grid by linear interpolation. DSO+T sorted and clipped 4-point bids before sampling.
* **Population scale as participant weight**, not an in-place rescaling of the aggregated retail curve.
* **Analytic wholesale curve.** The LSE evaluates `a·Q² + b·Q + c` directly, so DSO+T's automatic growth of `DSO_Q_max` (needed to keep a sampled curve covering the bids) is gone, and capacity is a fixed physical limit.
* **Industrial load per hour.** DSO+T added the first hour's value to all 48 hours.
* **Wholesale bids use the tariff** to convert retail prices. DSO+T's AMES conversion divided by a hard-coded 1.25 and ignored the distribution charge.
* **Retail supply prices capped at the retail cap.** DSO+T capped the congestion ramp at the wholesale cap.
* **Congestion ramp always applies above capacity.** DSO+T added it only when the trial-cleared quantity already exceeded capacity.
* **Transformer owning cost at the exact loading.** DSO+T paired the cost at loading (i+1)/n with loading i/n. The adder is also forced to be non-decreasing.

### Choices to check
* **Transformer pricing default.** `"average"` (DSO+T) is the default; `"marginal"` is available. Revisit if transformer degradation becomes a study focus, since marginal cost is the consistent supply price but changes prices substantially.
* **Who bids non-participating load.** Here it's the LSE, following the recommendation in the DSO Redesign comparison. The Entities document says the MO, and curve_and_agent says "the DSO".
* **Where population scaling lives.** In `do.py` as `PopulationModel`, labeled as scaffolding. It could move to a separate simulation layer.


# Not Implemented Yet

* **A DSO container and state machine.** The calling order is in the example script; the DSO Redesign's "DSO State Machine" section still needs designing.
* **HELICS wiring.** The `set_*` callbacks exist on the DO and LSE, but no federate maps topics to them. Without a wholesale federate, the LSE prices from its forecast throughout (DSO+T without AMES).
* **DO validation with a power flow.** `validate_schedule` checks capacity only.
* **Several LSEs and MOs per DSO** (e.g. one per tariff). The entities don't prevent it, but nothing composes them yet.
* **Settlement records from agents.** The MO doesn't receive the agents' reconciliation data; billing is energy × RT price per meter.
* **Metrics.** Results are returned as objects; the example writes its own CSVs. No `MetricsStore` integration.


# Testing and Example

* [test_dso_entities.py](../../test/agent_redesign/test_dso_entities.py): unit tests for each entity and the clearing routine, plus parity tests against the original `DSOMarket` and `RetailMarket` for the tariff, wholesale coefficients, trial clearing, retail clearing, transformer owning cost, AMES bid conversion and price-forecast smoothing. The original classes' schedule-server client is replaced by a dummy.
* [examples/capabilities/agent_redesign](../../../../examples/capabilities/agent_redesign/): `prepare_case.py` writes a case with a handful of houses, each with a participating HVAC and EV on the physics stubs. `run_case.py` runs the three entities through hourly DA and 5-minute RT markets. `dashboard.py` builds an HTML dashboard of prices, load against capacity, comfort and EV charging.


## curve_and_agent Abstractions

A few of these abstractions would clearly help `agent_redesign`; most of the rest belong to later stages or have already been replaced by better designs. You can't import any of them as they stand, though: they use top-level imports (`from abstractions...`, `from data_types import ...`) that fail inside `tesp_support`. Treat the folder as a reference to copy ideas from, not a dependency.

**Where they would help most: the duplication between your two agent stubs.** `hvac_agent_stub.py` and `ev_agent_stub.py` each define their own copies of the same pieces:
- shared types: `MarketHorizon`, `ClearedInterval`, `ObservationMode`, `AmenityMetric`/`AmenityPoint`, `GridLABDConnection`;
- the same Observer/Actuator ABC pattern;
- an agent class with the same 12 methods (`observe`, `update`, `formulate_bid_da/rt`, `clear_rt/da`, `dispatch_da`, `apply_cleared_quantity`, `release`, …).

The agent classes differ only in their forecast arguments (`weather, house` for HVAC, none for EV). That is the problem `curve_and_agent` already solved with a forecast bundle and a generic agent. With water heater, battery and PV still to come, now is the time to pull these out, before there are five copies.

**My verdict on each abstraction:**

| Abstraction | Verdict | Why |
|---|---|---|
| `AbstractSimulatorInterface` | **Adapt** | Keep the rule that there is exactly one read point and one write point, but keep your split into Observer and Actuator. That split lets GridLAB-D, physics-stub and statistical observers be swapped independently, which a single read/write class can't. Drop its `GridLABDInterface`: you already found its property-name bugs. |
| `AbstractDeviceState` | **Adapt (minimal)** | Its idea of a small common contract (`power_kw`, timestamp, source, uncertainty) is worth having on `HVACObservation`/`EVObservation`. Its concrete state classes mix measured values with configuration, which your Observation/Definition split rightly fixed. |
| `AbstractDeviceModel` (estimate flexibility, translate power to a command) | **Adopt the shape** | This matches what your stubs already do: a flexibility model plus a controller. Make two small ABCs: `FlexibilityModel.define_flexibility(observation, definition, horizon, forecasts)` and `Controller.command(interval, cleared_kw)`. The `FlexibilityEnvelope` p50/p90/p99 fields are the hook your statistical stubs will need. |
| `AbstractDeviceAgent` | **Adapt as a concrete base, not an ABC** | Its 11 abstract methods (ledger, reconciliation, performance logging) go beyond your two-task scope. A generic `DeviceAgent` that composes an observer, flexibility model, controller, actuator and bidder, and takes a forecast bundle, would replace both stub agent classes. |
| `AbstractDataStreamManager`, forecasts, `AbstractUncertaintyModel` | **Partly now, the rest later** | Use a shared forecast module now (`WeatherForecast` and `HouseForecast` already need sharing). Event forecasts (EV arrivals, water draws) and σ(τ) uncertainty matter when the water heater agent and statistical stubs arrive. |
| `AbstractPreferenceCurve` | **Superseded** | Your `preference_curve.py` is leaner and correctly keeps bid sampling in `bid_formulation`; this ABC folds bid sampling into the curve. Its bidirectional battery curve is still worth reading when you build the battery agent. |
| `AbstractPlanningOptimizer` | **Later, and important** | This is the natural slot for DSO+T's DA optimizations (`DA_optimal_quantities`) and the cross-hour effects your stubs currently ignore (pre-cooling, battery and water-heater storage). |
| `AbstractMarketObject` + `MarketPhase`/`IterationType` | **Design input for the DSO state machine** | The nine-phase lifecycle is a good vocabulary for the state machine both redesign docs still list as open. Reconcile it with `MarketStateMachine` before using either. |
| `AbstractMarketCommunication` | **Later** | Worth having once agents run outside the DSO process (HELICS). Its transport contract (`submit`/`receive`) needs to be rewritten against the `dmo.py` API. |
| `AbstractMarketOperator`, `AbstractDSOLoadEstimationEngine` | **Superseded** by `dmo.py`/`lse.py` | Their useful ideas are already carried over: committed flexible load (`cleared_flexible_kw`) and the metering correction (`wholesale_bid_rt`). Informational clearing rounds are the one idea not yet in `dmo.py`. |
| `FlexibilityLedger`, `PenaltyModel`, `DispatchOptimizer`, `CommandArbiter`, `PriceForecastService` | **Defer** | These exist for one device serving several products at once (energy plus regulation or reserves), with delivery penalties. DSO+T was energy-only, and adding them now would be scope creep. |

**What I'd suggest doing:** add one small `agent_redesign/abstractions.py` containing:
- the shared types listed above;
- generic Observer/Actuator ABCs;
- the `FlexibilityModel` and `Controller` ABCs, plus a common interval-flexibility contract (`q_min`, `q_max`, `q_baseline`, `q_capacity`, amenity map, `is_transactive`) that produces `bidding.Flexibility`;
- a concrete `DeviceAgent` base that takes a forecast bundle.

Then refactor both stubs onto it, keeping their public method names so your 53 HVAC-stub tests and the example still run unchanged.

Would you like me to do that refactor? Or would you rather keep the stubs separate until the water heater agent forces the question?