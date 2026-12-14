# What is the DSO?

In DSO+T the DSO was one simulated entity spread across `substation.py`, `dso_market.py` and `retail_market.py`. Following the [DSO Redesign](../../../../design/DSO_redesign/DSO%20Redesign.md), the redesign splits it into three entities, each in its own module:

Module | Entity | Class | Description
-- | -- | -- | --
`do.py` | Distribution System Owner/Operator (DO) | `DistributionOwner` | Owns the wires: metering, capacity, and the price the physical system adds to delivery.
`mo.py` | Distribution Market Operator (MO) | `MarketOperator` | Runs the retail market: collects bids, clears them, reports results.
`lse.py` | Load-Serving Entity (LSE) | `LoadServingEntity` | The retailer: prices energy, bids the load nobody else bids, procures from the wholesale market, bills customers.

*`dso.py` (class `DSO`) composes one of each, hosts the retail market participants, and runs their market cycle in order, the job `substation.py` did in DSO+T. See [The DSO container](#the-dso-container-dsopy).*

The device agents (`hvac_agent_stub.py`, `ev_agent_stub.py`, both built on `abstractions.DeviceAgent`) and the bid scripts (`preference_curve.py`, `bid_formulation.py`) are described in [agent_structure.md](agent_structure.md). The only thing the DSO entities need from them is a bid in the `bid_formulation` format.


## How the pieces connect

### Dependencies

```
                      dso.py  (DSO container)
                    /    |    \
bid_formulation.py  <--  mo.py  <--  lse.py  -->  do.py
        ^                                            (no imports from the others)
        |
device agents (abstractions.py)
```

* `mo.py` depends only on `bid_formulation` (to validate and evaluate bids). It defines the market data types: `DemandCurve`, `SupplyCurve`, `ClearingResult`, `ClearingType`, and the intersection routine `clear_curves`.
* `lse.py` uses those types and reads the DO's capacity and network price adder.
* `do.py` imports nothing from the other two. The DO doesn't trade.
* No entity holds a reference to another. They exchange data objects, so each can be tested alone and later moved behind a message interface (HELICS or in-process) without changing its logic.
* `dso.py` holds one of each and passes the data objects between them. It reaches the agents only through the `MarketParticipant` protocol, and doesn't import the agent modules.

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
Retail price estimate | `retail_price_estimate(start, hours, quantity_kw)` | `initial_forecast` before the first DA clearing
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


## The DSO container (`dso.py`)

*Composes one DO, MO and LSE, hosts the retail market participants, and runs their market cycle in order.*

The DSO hosts the participants (device agents), as the DSO+T substation federate did to keep memory use down. It reaches them only through the `MarketParticipant` protocol (`formulate_bid_da`, `formulate_bid_rt`, `clear_da`, `clear_rt`, and a `name`). `abstractions.DeviceAgent` satisfies it, and a proxy for an agent in another federate could too.

### Market phases

Each market, DA and RT, moves through explicit phases. Calling a step out of order raises an error, so the ordering DSO+T guaranteed only by the order of its code is enforced:

```
IDLE --open--> OPEN --clear--> CLEARED --dispatch--> IDLE
```

Step | DA | RT | What happens
-- | -- | -- | --
open | `open_da(t, loads, generation, meter_of)` | `open_rt(t)` | The MO opens; hosted participants bid (DA: against `price_forecast(t)`); the LSE bids the inflexible load (weighted by the population scale) and the industrial load (unweighted).
clear | `clear_da()` | `clear_rt()` | The LSE trial-clears and offers supply curves; the MO clears; the LSE forms the wholesale bid (DA: only at the `wholesale_da_hour` window). DA: the DO checks the cleared schedule against its limits.
dispatch | `dispatch_da()` | `dispatch_rt()` | Cleared prices go to the participants; their responses (schedules, commands) are recorded.

`run_da` and `run_rt` run all three steps and return a `DAOutcome` or `RTOutcome` holding everything that passed between the entities (demand curves, trial clearings, supply curves, clearing results, wholesale bids, participant responses). Calling the steps separately lets a co-simulation close the gate before the interval boundary (DSO+T collected RT bids 30 s and DA bids 60 s early) and clear on the boundary.

`settle_rt(meter_kw)` meters the last cleared RT interval: the DO records the meter readings and substation load, and the LSE bills the energy at the interval's price. It can run at any time after the clearing.

Run the first DA market before the first RT market: agents take their RT reference prices from their DA bids.

### Price forecast for participants

`price_forecast(t)` is the MO's retail price forecast once a DA market has cleared. Before that it is the LSE's `retail_price_estimate` at `initial_forecast_load_pu` (default 0.5) of substation capacity, which is what `run_case.py` used to compute inline.

### Measured load for the RT wholesale bid

`measured_load_kw()` is the DO's rolling mean times the population scale, or None before the first measurement and in reference-load mode. None means the wholesale bid isn't corrected. Before the DSO existed, `run_case.py` passed 0 on the first interval, which shifted that interval's wholesale bid by the whole cleared quantity (0 MW bid instead of ~0.03 MW). DSO+T avoided this by starting wholesale RT bidding at the end of day 1.


## A market cycle

The order is what `substation.py` did, without HELICS timing. [run_case.py](../../../../examples/capabilities/agent_redesign/run_case.py) implements it.

```python
dso = DSO.from_dsot_config("DSO_1", dso_cfg, retail_cfg, site_agents, rt_interval=dt.timedelta(minutes=5))
for agent in agents:
    dso.add_participant(agent, meter_id=...)       # registers with the MO; weight = population scale

while t < end:
    if dso.last_rt is not None:                    # meter and bill the previous interval
        dso.settle_rt({meter_id: kw, ...})
    if t.minute == 0:                              # every hour: day-ahead (48-hour window)
        da = dso.run_da(t, loads={...}, meter_of={...})
    rt = dso.run_rt(t)                             # every 5 minutes: real time
    t += dt.timedelta(minutes=5)
```

What the DSO does inside each step, in terms of the entities:

```python
# open_da(t)
forecast = mo.price_forecast.forecast or lse.retail_price_estimate(t, 48, 0.5 * do.capacity_kw)
mo.open_da(t)
for agent in agents:
    mo.submit_bids_da(agent.name, agent.formulate_bid_da(t, forecast, hours=48))
mo.submit_inflexible_da("inflexible_load", lse.inflexible.estimate_da(loads=...), weight=do.population.scale)
mo.submit_inflexible_da("industrial_load", lse.industrial_da_kw())
# clear_da()
demands = mo.demand_curves_da()
lse.trial_clear_da(demands, t, do.capacity_kw)
results = mo.clear_da(lse.supply_curves_da(do, t))       # also updates mo.price_forecast
do.validate_schedule([r.quantity for r in results])
if t.hour == 10:
    da_bid = lse.wholesale_bid_da(demands, [r.quantity for r in results], t, do.supply_limit_kw)
# dispatch_da()
for agent in agents:
    agent.clear_da([r.price for r in results])

# open_rt(t)
mo.open_rt(t)
for agent in agents:
    mo.submit_bid_rt(agent.name, agent.formulate_bid_rt(t, minutes=5))
mo.submit_inflexible_rt("inflexible_load", lse.inflexible.next_rt(), weight=do.population.scale)
mo.submit_inflexible_rt("industrial_load", lse.industrial_rt_kw())
# clear_rt()
demand = mo.demand_curve_rt()
lse.trial_clear_rt(demand, t, do.capacity_kw)
result = mo.clear_rt(lse.supply_curve_rt(do, t))
rt_bid = lse.wholesale_bid_rt(demand, result.quantity, measured_kw=dso.measured_load_kw(),
                              industrial_kw=lse.industrial_rt_kw(), limit_kw=do.supply_limit_kw)
# dispatch_rt()
for agent in agents:
    agent.clear_rt(result.price)                          # cleared price -> setpoints

# settle_rt(meter_kw)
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

`DSO.from_dsot_config(name, dso_config, retail_config, site_agents)` builds all three (the MO's default weight is the DO's population scale). It passes `lse_options` to the LSE's constructor and takes the DSO's own options: `rt_interval` (default 5 minutes), `wholesale_da_hour` (default 10) and `initial_forecast_load_pu` (default 0.5).

## Flexibility Object

* Device-agnostic bid formation depends on it. If the agent goes straight from its own optimization to a bid, bid formation becomes device-specific again. That is how DSO+T ended up with four bid formulations and the inconsistencies listed in the agent doc's bug table: slider effects, deadband units, sign conventions, broken price-to-quantity conversion.
* Other entities need device capability.
    * The LSE's inflexible-load estimate uses the baselines of non-participating devices.
    * DO validation would need device limits.
    * Any aggregator or third-party bidder needs to know what devices can do.

### Planner

The planner sits inside each device agent, on the day-ahead (DA) path only. The DSO, MO and LSE don't change at all. They still  only receive bids in the `bid_formulation` format. What changes is how an agent builds its DA bids. It plans its whole 48-hour window against the price forecast, then bids a jointly feasible range around that plan. That's why the EVs now wait for cheaper hours: the old per-interval bidder could only compare each interval's price with the forecast for that same interval.

```mermaid
    flowchart LR
        OBS["Observer<br/>device state"] --> FM["FlexibilityModel"]
        FM -->|"define_flexibility<br/>(one interval)"| RT["RT bid<br/>(unchanged)"]
        FM -->|"define_envelope<br/>(48 h state model)"| PL["Planner.plan<br/>(one LP)"]
        FC["MO retail price forecast"] -.-> PL
        PL --> DP["DevicePlan<br/>Q_opt and box [lo, hi]"]
        DP -->|"market_flexibility"| DA["DA bids anchored at<br/>(p_t, Q_opt[t]), limited to the box"]
        DA --> MO["MO"]
        RT --> MO
```

The prices the planner uses are the forecast the DSO gives agents when it opens each DA market. That's the MO's retail forecast after the first DA clearing, and the LSE's `retail_price_estimate` before it.

#### The problem it solves
Per-interval flexibility (a `Q_min`, `Q_max` and baseline for each hour) assumes every earlier hour ran at baseline. So the ranges for different hours aren't jointly feasible. An HVAC cleared at `Q_min` hour after hour, for example, drifts far outside its comfort band. The planner works from the envelope instead and solves one LP that chooses two things 
* The plan `Q_opt[t]`, trading cost against comfort as DSO+T's DA optimization did.
* A box `[lo_t, hi_t]` around the plan in which every schedule meets every limit, including the soft ones.

The objective has four linear terms:
| Term | What it does |
|---|---|
| Cost: `w_p · normalized price · q · dt / q_cap` | Pushes energy toward cheaper hours. `w_p` is the customer's slider. |
| Comfort: `comfort_gain · \|y − y_ref\| / y_scale` | Keeps the state near its reference trajectory. |
| Violation: `violation_penalty · soft-limit violation` | Keeps the plan inside the comfort band and departure targets when it can. |
| Flexibility: `− flexibility_weight · urgency · box utility` | Rewards leaving room around the plan for the market. |

**How the box is guaranteed**. For a linear limit, the worst case over a box is always at one of its corners, and that corner can be written linearly in lo and hi. This is what keeps the guarantee exact while the problem stays an LP. For an EV, stored energy only rises with charging power. So the lowest energy the box allows is "every hour clears at lo", and the highest is "every hour clears at hi". The departure target must hold in the first case and soc_max in the second. Then any mix of hourly clearings in between is safe.

**Why the flexibility term is needed.** A plan that's optimal for the forecast uses up the comfort margin itself, for example by charging just enough at the last moment. That leaves the market no room to adjust. The flexibility term trades a little of the objective for width. Width is valued in tiers (the first 10% of the power range at 4, the next 20% at 2, the rest at 1), so every interval gets some width before any gets a lot. Near intervals count up to twice as much as the last one.

**Fallbacks**. If the box from the combined LP doesn't pass the check, a second LP (feasible_box) recomputes it around the plan. If a solve fails, the plan falls back to the baseline and the box collapses to the plan, which gives vertical bids

#### Implmentation Notes

1. Only the shape of the price forecast matters. Prices are normalized over the window as `(p − p_min)/(p_max − p_min)`. The planner reacts to when prices are high, not how high. A flat forecast gives no price incentive at all, whatever its level.

2. For the EV, comfort means staying near uncontrolled charging. This part comes from the `define_envelope` code in ev_agent_stub.py. There, `y_ref` is the stored-energy trajectory under the baseline, i.e. charging at full rate from arrival. So the comfort term penalizes being below the uncontrolled SoC, even when the departure target is safe. This term is what limits how far the planner defers charging. Comfort's weight relative to price is `comfort_gain / slider`. This links to the open item: once the planner's objective expresses the customer's trade-off, it matters whether the slider or a separate k sets it.

3. The planner doesn't use the amenity map. Planning uses only the envelope and the comfort deviation. The amenity map and preference curve come in afterwards, when bids are built around `(p_t, Q_opt[t])`. 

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
* **No RT wholesale bid correction before the first load measurement.** DSO+T started wholesale RT bidding at the end of day 1, by which time measurements existed.

### Choices to check
* **Transformer pricing default.** `"average"` (DSO+T) is the default; `"marginal"` is available. Revisit if transformer degradation becomes a study focus, since marginal cost is the consistent supply price but changes prices substantially.
* **Who bids non-participating load.** Here it's the LSE, following the recommendation in the DSO Redesign comparison. The Entities document says the MO, and curve_and_agent says "the DSO".
* **Where population scaling lives.** In `do.py` as `PopulationModel`, labeled as scaffolding. It could move to a separate simulation layer.
* **The DSO hosts agents.** It calls them through the `MarketParticipant` protocol, following DSO+T (agents inside the DSO federate). If agents move to their own federates, a proxy implementing the protocol keeps `dso.py` unchanged.
* **Three phases per market.** open / clear / dispatch is the minimum that separates gate closure from clearing. The DSO Redesign's "DSO State Machine" (TENT ideas, curve_and_agent's nine `MarketPhase`s) may want more, e.g. informational clearing rounds.


# Not Implemented Yet

* **HELICS timing.** The DSO's phases separate gate closure from clearing, but nothing schedules them against HELICS time yet (DSO+T: RT bids 30 s and DA bids 60 s before the boundary; wholesale DA results at 14:00).
* **HELICS wiring.** The `set_*` callbacks exist on the DO and LSE, but no federate maps topics to them. Without a wholesale federate, the LSE prices from its forecast throughout (DSO+T without AMES).
* **DO validation with a power flow.** `validate_schedule` checks capacity only.
* **Several LSEs and MOs per DSO** (e.g. one per tariff), and an LSE without an MO. The entities don't prevent it, but the DSO holds one of each: with several LSEs, the DO's capacity would have to be allocated among their supply curves.
* **Reference-load mode in the DSO.** The LSE supports it (`estimate_from_reference`), but `open_da` always estimates inflexible load from the profiles it is given.
* **Settlement records from agents.** The MO doesn't receive the agents' reconciliation data; billing is energy × RT price per meter.
* **Metrics.** Results are returned as objects; the example writes its own CSVs. No `MetricsStore` integration.


# Testing and Example

* [test_dso_entities.py](../../test/agent_redesign/test_dso_entities.py): unit tests for each entity and the clearing routine, plus parity tests against the original `DSOMarket` and `RetailMarket` for the tariff, wholesale coefficients, trial clearing, retail clearing, transformer owning cost, AMES bid conversion and price-forecast smoothing. The original classes' schedule-server client is replaced by a dummy.
* [test_dso.py](../../test/agent_redesign/test_dso.py): the DSO container with fake participants (phase enforcement, price forecast before and after the first clearing, bid weighting, the 10:00 wholesale DA bid, measured-load correction, settlement) and with real EV agents.
* [test_abstractions.py](../../test/agent_redesign/test_abstractions.py): the shared agent types and the `DeviceAgent` market cycle on a toy device, and the EV agent on `DeviceAgent`.
* [examples/capabilities/agent_redesign](../../../../examples/capabilities/agent_redesign/): `prepare_case.py` writes a case with a handful of houses, each with a participating HVAC and EV on the physics stubs. `run_case.py` runs them through hourly DA and 5-minute RT markets with a `DSO`. `dashboard.py` builds an HTML dashboard of prices, load against capacity, comfort and EV charging. Moving `run_case.py` onto the `DSO` reproduced every result file of the earlier version exactly, except the first interval's RT wholesale bid (see [Measured load for the RT wholesale bid](#measured-load-for-the-rt-wholesale-bid)).


## curve_and_agent Abstractions

*The review below was written before the refactor. For what was actually used from curve_and_agent, how it was adapted and how it differs, see [abstractions_vs_curve_and_agent.md](abstractions_vs_curve_and_agent.md).*

A few of these abstractions would clearly help `agent_redesign`; most of the rest belong to later stages or have already been replaced by better designs. You can't import any of them as they stand, though: they use top-level imports (`from abstractions...`, `from data_types import ...`) that fail inside `tesp_support`. Treat the folder as a reference to copy ideas from, not a dependency.

**Where they helped most: the duplication between the two agent stubs.** `hvac_agent_stub.py` and `ev_agent_stub.py` each defined their own copies of the same pieces:
- shared types: `MarketHorizon`, `ClearedInterval`, `ObservationMode`, `AmenityMetric`/`AmenityPoint`, `GridLABDConnection`;
- the same Observer/Actuator ABC pattern;
- an agent class with the same 12 methods (`observe`, `update`, `formulate_bid_da/rt`, `clear_rt/da`, `dispatch_da`, `apply_cleared_quantity`, `release`, …).

The agent classes differed only in their forecast arguments (`weather, house` for HVAC, none for EV). That is the problem `curve_and_agent` already solved with a forecast bundle and a generic agent. These are now pulled out into `abstractions.py` (below), before water heater, battery and PV add more copies.

**Verdict on each abstraction:**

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
| `AbstractMarketCommunication` | **Later** | Worth having once agents run outside the DSO process (HELICS). Its transport contract (`submit`/`receive`) needs to be rewritten against the `mo.py` API. |
| `AbstractMarketOperator`, `AbstractDSOLoadEstimationEngine` | **Superseded** by `mo.py`/`lse.py` | Their useful ideas are already carried over: committed flexible load (`cleared_flexible_kw`) and the metering correction (`wholesale_bid_rt`). Informational clearing rounds are the one idea not yet in `mo.py`. |
| `FlexibilityLedger`, `PenaltyModel`, `DispatchOptimizer`, `CommandArbiter`, `PriceForecastService` | **Defer** | These exist for one device serving several products at once (energy plus regulation or reserves), with delivery penalties. DSO+T was energy-only, and adding them now would be scope creep. |

### What `abstractions.py` contains

Part | Contents
-- | --
Shared types | `MarketHorizon` (now with `end`), `ClearedInterval`, `ObservationMode`, `AmenityPoint`, `GridLABDConnection`/`GridLABDWriter`, and the `DeviceObservation` protocol (`timestamp`, `source`, `uncertainty`, `power_kw`; `HVACObservation.power_kw` returns `hvac_kw`)
Forecasts | `StepForecast` (the step-wise averaging base), `WeatherForecast` (moved from the HVAC stub; `HouseForecast` stays there, subclassing `StepForecast`), and `ForecastBundle`, whose `require(name)` names a missing forecast
Task 1 | `Observer[Obs]`, `Actuator[Cmd]`, and `scaled_definition` (the parameter scaling both physics stubs had)
Task 2 | `AmenityMetric` (name and unit; each device subclasses it with its own abstract methods) and `resolve_amenity_metric`; the `IntervalFlexibility` contract (`is_transactive`, plus `amenity_at` and `market_flexibility` → `bidding.Flexibility`); `DeviceFlexibility[Obs, Interval]`; `FlexibilityModel.define_flexibility(observation, definition, horizon, forecasts)`
Control | `Controller.command(interval, cleared_kw)` and `Controller.customer_command(interval, cleared_kw=None)`: the command that leaves the device to the customer
Agent | `DeviceAgent`: the full market cycle. The only device-specific hook is `dispatch_target` (the EV keeps it at or above Q_min). With a `planner.Planner`, DA bids come from the plan and jointly feasible box over the device's envelope.
Multi-period flexibility | `FlexibilityEnvelope` (linear state model with power, physical and requirement limits) and `PowerCut`, from `FlexibilityModel.define_envelope`; see [agent_structure.md](agent_structure.md#multi-period-flexibility-envelope-and-planner)

`HVACAgentStub` and `EVAgentStub` are now constructors on top of `DeviceAgent`. Every name the tests and example import from the stub modules still works. These calls changed:

* Flexibility models take `(observation, definition, horizon, forecasts)`. The HVAC model used to take `(observation, definition, weather, house, horizon)`.
* HVAC agent methods take a `ForecastBundle`, or use the agent's `forecasts` attribute, instead of `weather, house` arguments. That gives every agent the same signatures, so the DSO can call any of them without knowing which forecasts each one uses. Four call sites in `test_hvac_agent_stub.py` changed accordingly; no assertions changed.
* Controllers: `HVACSetpointController.setpoints` → `command`, with the agent's old `_customer_command` → `customer_command`. `EVChargeController.setpoint` → `command`, `uncontrolled` → `customer_command`.
* The non-transactive-interval warning now reads "leaving the device to the customer" for both devices.



# Market Information Flow

How information moves to and from the retail market (MO) in one RT interval. Solid arrows are market data, numbered in the order the DSO ([dso.py](dso.py)) passes them. Dashed arrows are physical or feedback links outside the market interval. The DA market follows the same steps with one value per window hour (differences below).

```mermaid
flowchart TB
    AG["Device agents<br/>HVAC, EV, ..."]
    PHY["Physical system<br/>GridLAB-D or physics stubs"]
    WM["Wholesale market"]

    subgraph DSO
        MO["MO<br/>retail market"]
        LSE["LSE<br/>retailer"]
        DO["DO<br/>wires"]
    end

    AG -->|"(1) bids [[Q, P], ...]"| MO
    LSE -->|"(2) inflexible load<br/>(vertical bid)"| MO
    MO -->|"(3) aggregated DemandCurve"| LSE
    WM -->|"(4) LMP, cleared Q<br/>(latest result, if any)"| LSE
    DO -->|"(5) capacity, supply limit,<br/>network price adder"| LSE
    LSE -->|"(6) SupplyCurve"| MO
    MO -->|"(7) cleared quantity"| LSE
    DO -->|"(8) measured substation load"| LSE
    LSE -->|"(9) wholesale bid"| WM
    MO -->|"(10) cleared price"| AG
    DO -->|"(11) energy by meter"| LSE

    MO -.->|"retail price forecast<br/>(after each DA clearing)"| AG
    DO -.->|"population scale<br/>= bid weight"| MO
    PHY -.->|"device state"| AG
    AG -.->|"setpoints"| PHY
    PHY -.->|"substation load,<br/>meter readings"| DO
```

Step | DSO step | From → To | What | Call
-- | -- | -- | -- | --
1 | `open_rt` | Device agents → MO | Bid for the interval | `agent.formulate_bid_rt` → `mo.submit_bid_rt`
2 | `open_rt` | LSE → MO | Load that doesn't bid, weighted by the population scale (industrial load unweighted) | `lse.inflexible.next_rt` → `mo.submit_inflexible_rt`
3 | `clear_rt` | MO → LSE | Weighted sum of all bids on the price grid | `mo.demand_curve_rt` → `lse.trial_clear_rt`
4 | (callback) | Wholesale market → LSE | Latest RT LMP and cleared quantity, used by the trial clearing. Until the first one arrives, the LSE trial-clears against its forecast curve | `lse.set_lmp_rt`, `lse.set_cleared_q_rt`
5 | `clear_rt` | DO → LSE | Physical limits and the price the system adds per kWh | `do.capacity_kw`, `do.supply_limit_kw`, `do.network_price_adder`
6 | `clear_rt` | LSE → MO | Supply offered for the interval | `lse.supply_curve_rt(do)` → `mo.clear_rt`
7 | `clear_rt` | MO → LSE | Total cleared quantity | `result.quantity` → `lse.wholesale_bid_rt`
8 | `clear_rt` | DO → LSE | Rolling mean of measured load from earlier intervals, × population scale, to correct the wholesale bid (none before the first measurement) | `dso.measured_load_kw` (`do.substation_load_mean_kw`)
9 | `clear_rt` | LSE → wholesale market | Demand fitted to the AMES quadratic format | `lse.wholesale_bid_rt` → `WholesaleBid`
10 | `dispatch_rt` | MO → device agents | Cleared price; each agent turns it into its own quantity and setpoints | `result.price` → `agent.clear_rt`
11 | `settle_rt` | DO → LSE | Metered energy once the interval closes, billed at the cleared price | `do.reset_energy` → `lse.settle`

**Day-ahead differences**

* Every quantity, curve and price is a list over the 48-hour window (`submit_bids_da`, `demand_curves_da`, `supply_curves_da`, `clear_da`).
* `clear_da` also updates the MO's retail price forecast, which agents use to form their next DA bids (the dashed MO → agents arrow). Before the first DA clearing, the DSO gives agents the LSE's `retail_price_estimate` instead.
* `clear_da` has the DO check the cleared schedule against its limits (`do.validate_schedule`).
* DA trial clearing always uses the LSE's forecast curve. DA LMPs and cleared quantities (`set_lmp_da`, `set_cleared_q_da`) are stored but not used yet.
* The LSE sends a DA wholesale bid only at the 10:00 window (`wholesale_bid_da`), with no measured-load correction (steps 8 and 11 don't apply).
* Without a wholesale federate (see *HELICS wiring* above), step 4 never happens and the example records the wholesale bids in step 9 instead of sending them.