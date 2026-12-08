# Abstractions Mapping
 Comparing `agent_redesign/abstractions.py` vs. `curve_and_agent/abstractions`

How the shared agent abstractions in [abstractions.py](abstractions.py) (and the planner and DSO pieces that sit next to it) relate to the abstract base classes proposed in [curve_and_agent/abstractions](../curve_and_agent/abstractions/__init__.py): which ones were used, how they were adapted, and what was left out.

*Sources:* 

* the curve_and_agent ABCs, 
  * `curve_and_agent/data_types.py`, 
  * `curve_and_agent/economics/planning_optimizer.py`
  
  curve_and_agent can't be imported inside `tesp_support` (its modules use top-level imports such as `from abstractions...`), so nothing below is inherited from it; it is used as a template for the *agent_redesign* development process.

> **Name clash.** Both packages have a `FlexibilityEnvelope`, with different meanings. curve_and_agent's is the flexibility of **one interval** (Q_min, Q_max, Q_baseline, plus Q_min at 50/90/99% confidence). That corresponds to `IntervalFlexibility` in *agent_redesign*, which defines the **multi-period** flexibility over a whole horizon (a linear state model with limits), which curve_and_agent doesn't have.


## Summary

curve_and_agent ABC | Status | Where it went | Main difference
-- | -- | -- | --
`AbstractDeviceState` | Adapted | `DeviceObservation` (Protocol) | Measurements only; configuration moved to device definitions. `power_draw` → `power_kw`; no `device_type`; adds `timestamp`, `source`, `uncertainty`.
`AbstractSimulatorInterface` | Adapted (split) | `Observer[Obs]` + `Actuator[Cmd]` | Read and write are separate, so observers (GridLAB-D, physics stub, statistical stub) and actuators can be swapped independently. Time is passed in, not read from the simulator.
`AbstractDeviceModel` | Adapted (split) | `FlexibilityModel` + `Controller` | Flexibility over a whole horizon, with amenity maps; plus a multi-period envelope. Control uses what the model stored about the interval, not the raw state.
`FlexibilityEnvelope` (data type) | Adapted | `IntervalFlexibility` (+ `DeviceFlexibility` for a horizon) | Adds the amenity map, rated power, `is_transactive()` and the stored thermal response; no confidence variants yet.
`AbstractPlanningOptimizer` | Adapted (concrete) | `planner.Planner` | Device-agnostic: plans over the envelope only. One LP also finds a jointly feasible box for bidding. Solved with PySO's solver.
`AbstractDeviceAgent` | Adapted (concrete) | `DeviceAgent` | A concrete composition, not an 11-method ABC. No `step()`: the DSO drives market timing. Energy markets only.
`AbstractDataStreamManager`, `AbstractForecast`, `AbstractContinuousForecast` | Partly | `ForecastBundle`, `StepForecast`, `WeatherForecast` | A typed bundle instead of a string-keyed registry. No uncertainty, no event forecasts.
`AbstractConstraintStream` | Replaced | Device definitions and the envelope's limits | Constraints are part of the device model (comfort band, departure target), not separate streams.
`AbstractPreferenceCurve` | Superseded | `preference_curve.py` + `bid_formulation.py` | The curve and the bid sampling are separate modules; amenity cost lives with the device and the planner.
`AbstractMarketCommunication` | Replaced (other direction) | `dso.MarketParticipant` (Protocol) | The DSO calls the agent; no transport, no reconciliation.
`AbstractMarketObject` | Replaced (DSO side) | `dso.MarketPhase` | Three phases per market in the DSO, not nine per agent market cycle.
`AbstractMarketOperator`, `AbstractDSOLoadEstimationEngine` | Superseded | `mo.py`, `lse.py` | Concrete DSO entities; see [dso_structure.md](dso_structure.md).
`AbstractUncertaintyModel`, `AbstractEventForecast` | Not used yet | — | Needed for statistical stubs and the water heater.
`AbstractPenaltyModel`, `AbstractFlexibilityLedger`, `AbstractDispatchOptimizer`, `AbstractDeliveryValueCalculator`, `AbstractCommandArbiter` | Not used | — | Multi-product delivery (energy plus regulation or reserves) with penalties; out of scope for energy-only markets.
`AbstractPriceForecastService` | Not used | MO's `RetailPriceForecast`, published by the DSO | No per-agent price service and no informational clears.


## Adapted

### `AbstractDeviceState` → `DeviceObservation`

curve_and_agent | agent_redesign
-- | --
ABC with abstract properties `power_draw` and `device_type`. | `Protocol` with `timestamp`, `source` (`ObservationMode`), `uncertainty` and `power_kw`.
Concrete states (`HVACState`, ...) hold measurements **and** configuration: `HVACState` carries UA, capacitances, COPs, rated capacities, deadband and gain fractions. | Observations hold measurements only (`HVACObservation`, `EVObservation`); fixed parameters are in `HVACDefinition` / `EVDefinition`. A statistical stub doesn't have to invent UA values to fill in an observation.
Every state must inherit from the ABC. | Structural: a dataclass satisfies the protocol without inheriting. `HVACObservation.power_kw` is a property returning `hvac_kw`.
`device_type` enum on every state. | No device type; the class says what the device is. `source` records which observer produced it.

### `AbstractSimulatorInterface` → `Observer` + `Actuator`

curve_and_agent | agent_redesign
-- | --
One class: `read_device_state()`, `write_device_command(command) -> bool`, `read_simulation_time()`. | Two ABCs: `Observer.observe(sim_time)` and `Actuator.apply(command)`, generic in the observation and command types.
Constructor takes an opaque `connection`, `object_name` and `device_type`. | Each implementation takes what it needs. GridLAB-D implementations use the `GridLABDConnection` / `GridLABDWriter` protocols (`get_value` / `set_value` with `"object#property"` keys).
The agent reads the simulation clock. | The caller passes the time in; the DSO (or a script) owns the clock.
`GridLABDInterface` in the abstractions module is a stub raising `NotImplementedError`. The concrete `simulators/gridlabd_interface.py` divides `hvac_load` (already kW) by 1000, derives the mode from `power_state` (only ON/OFF), and reads capacitances under the wrong property names. | `GridLABDHVACObserver`, `GridLABDHVACActuator`, `GridLABDEVObserver` and `GridLABDEVActuator` are implemented; the HVAC property names were checked against `gridlabd --modhelp`, and the `evcharger_det` names can be overridden.

Kept from curve_and_agent: one read point and one write point per agent. Changed: a physics stub is both observer and actuator, which a single interface class handled implicitly, and an observer can be swapped without touching the actuator.

### `AbstractDeviceModel` → `FlexibilityModel` + `Controller`

curve_and_agent | agent_redesign
-- | --
`estimate_flexibility(state, forecasts: Dict, constraints: List, interval_duration)` returns one interval's `FlexibilityEnvelope`. | `define_flexibility(observation, definition, horizon, forecasts)` returns a `DeviceFlexibility` with one `IntervalFlexibility` per market interval (48 for DA, 1 for RT).
— | `define_envelope(flexibility, definition, forecasts)` returns the multi-period `FlexibilityEnvelope` for planning. It has a default that raises `NotImplementedError`, so devices without one still work without a planner.
`translate_power_to_command(target_power, state, interval_duration)` returns a generic `DeviceCommand` (setpoint, mode, power target, `auxiliary` dict). | `Controller.command(interval, cleared_kw)` returns a device-specific command (`HVACSetpointCommand`, `EVChargeCommand`). It reads the thermal or charging response the flexibility model stored on the interval, so control uses the same physics as the bid.
— | `Controller.customer_command(interval, cleared_kw=None)`: the command that leaves the device to the customer (non-transactive intervals, `release()`).
Both operations on one class, with `device_type`. | Two classes: one defines flexibility, the other translates control (the review's "separate control-translation module").
Constraints are a separate list argument. | Constraints are part of the definition (comfort band from the slider, departure target) and of the envelope's limits.

### `FlexibilityEnvelope` (curve_and_agent data type) → `IntervalFlexibility`

curve_and_agent `FlexibilityEnvelope` | agent_redesign `IntervalFlexibility`
-- | --
`Q_min`, `Q_max`, `Q_baseline` | `q_min_kw`, `q_max_kw`, `q_baseline_kw`
`Q_min_p50`, `Q_min_p90`, `Q_min_p99` | Not yet; add when the statistical stubs supply uncertainty.
`interval_start`, `interval_end` (float seconds) | `start`, `end` (`datetime`)
— | `q_capacity_kw`, `amenity_map` (power → amenity), `baseline_amenity`, `is_transactive()`, `amenity_at()`, `market_flexibility()` → `bidding.Flexibility`
— | Device-specific fields on the concrete dataclass (HVAC: mode, comfort band, the response for control; EV: plugged-in hours, departure target).

It is an ABC that device dataclasses subclass, not one shared dataclass, so each device carries what its controller needs.

### `AbstractPlanningOptimizer` → `planner.Planner`

curve_and_agent | agent_redesign
-- | --
ABC with `solve(current_state, price_trajectory, forecasts, constraints, interval_duration, planning_horizon, customer_preference_k, **kwargs)`; holds the device model. | Concrete `Planner.plan(envelope, prices)`. It sees only the `FlexibilityEnvelope`, so one implementation serves every device.
Device-specific branches in the concrete class: a greedy forward pass for batteries, dynamic programming on a 1-node ETP for HVAC, a price-ratio heuristic otherwise. No external solver. | One LP, built in Pyomo and solved with the solver PySO uses (`PSST_SOLVER`, default CBC). It uses the exact 2-node HVAC model and the EV charge-curve taper from the envelope.
Objective: k · normalized price · Q + (1−k) · squared normalized comfort deviation + 0.001 · k · Q² (DSO+T). | Slider · normalized price · Q + 0.1 · linear normalized comfort deviation + a penalty on soft-limit violations. The slider sets both the comfort band and the price weight; the comfort term is linear to keep an LP.
Returns `PlanningResult`: per-interval (t0, t1, target Q, target amenity), `V_stored`, total cost and revenue, cycles. | Returns `DevicePlan`: planned `q`, the jointly feasible box `lo`/`hi`, planned outputs `y`, and whether it solved. `market_flexibility()` turns it into bids anchored at (forecast price, planned quantity).
— | **Joint-feasibility box** (new): the widest per-hour range around the plan in which every combination of hourly quantities meets every limit, with a small value on width. curve_and_agent bids each interval separately and has no such guarantee.
`V_stored` (marginal value of stored energy) for batteries. | Not computed. It is the dual of the envelope's state constraints and could be read from the LP when batteries are added.

### `AbstractDeviceAgent` → `DeviceAgent`

curve_and_agent | agent_redesign
-- | --
ABC with 11 abstract methods: `initialize`, `register_market`, `spawn_market_cycle`, `observe_device_state`, `estimate_flexibility`, `generate_preference_curve`, `formulate_bid`, `evaluate_price_response`, `translate_to_control`, `log_performance`, `reconcile`, plus `step(current_time)`. | Concrete class that composes an observer, a flexibility model, a controller, a bidder, an actuator, default forecasts and an optional planner. The HVAC and EV agents are short constructors on top of it.
Constructor: `(agent_id, device_type, simulator, customer_preference_k, data_stream_manager)`. | `(name, definition, observer, flexibility_model, controller, bidder, actuator, forecasts, planner)`. The preference factor k lives in the bidder's `PreferenceParameters`; the slider lives in the definition.
The agent drives itself: `step()` checks its market objects for phase transitions. | The DSO drives the agent through `formulate_bid_da/rt` and `clear_da/rt` (see `dso.py`). The agent has no clock and no market objects.
Several markets and products per agent (`register_market`), with penalty models and a flexibility ledger. | Retail energy only: one DA and one RT market.
Performance logging and settlement (`log_performance`, `reconcile`). | Not implemented; the LSE bills from DO meter readings.
— | Device hook `dispatch_target` (the EV never dispatches below its current Q_min).

### Forecasts and data streams → `ForecastBundle`, `StepForecast`, `WeatherForecast`

curve_and_agent | agent_redesign
-- | --
`AbstractDataStreamManager`: a registry of continuous streams, event streams, schedules and constraints by string id, with `get_forecast_bundle(t0, t1) -> Dict[str, Any]`. | `ForecastBundle`: a frozen dataclass with named, typed fields (`weather`, `house`) and `require(name)`. Each agent keeps a default bundle, so the DSO can bid for every agent without knowing which forecasts it uses.
`AbstractContinuousForecast` with `get_at`, `get_series`, `get_expected_at`, `get_uncertainty_at`. | `StepForecast` with `at(time)` and `mean_over(t0, t1)` (time-weighted averaging over a market interval). `WeatherForecast` subclasses it; `HouseForecast` (in the HVAC stub) does too.
`AbstractEventForecast` (showers, EV arrivals) and `AbstractUncertaintyModel` (σ by lead time). | Not yet. The EV's travel schedule is deterministic (`EVTravelSchedule` in the definition).
Schedules as low-uncertainty forecasts. | The thermostat schedule becomes the house forecast's setpoints (`HouseForecast.from_schedule`).


## Superseded or replaced

- **`AbstractPreferenceCurve`.** Its isoelastic idea is kept, in `preference_curve.py`, as a shifted isoelastic curve that handles Q₀ = 0 and negative quantities. The ABC bundled four jobs; they are now split:
  - **Evaluation:** `preference_curve.py`.
  - **Bid sampling:** `bid_formulation.py` (`BidConfig`, any number of points).
  - **Clamping:** `bidding.Flexibility.clamp`.
  - **Amenity cost:** the device's `AmenityMetric`, and the comfort term in the planner.

  The bidirectional battery curve has not been ported.
- **`AbstractMarketCommunication`** (agent side: `submit_bid`, `receive_clear`, `submit_reconciliation`). Replaced by `dso.MarketParticipant`, which works the other way: the DSO calls the agent, as DSO+T's substation did. Agents running in other federates would need a proxy implementing that protocol.
- **`AbstractMarketObject`** (nine phases per market cycle, per agent). Replaced by the DSO's three phases per market (IDLE → OPEN → CLEARED). Overlapping cycles, informational iterations and settlement phases aren't represented.
- **`AbstractMarketOperator` / `AbstractDSOLoadEstimationEngine`.** Superseded by the concrete MO and LSE:
  - `get_total_flexible_committed` → `mo.cleared_flexible_kw`.
  - `update_with_metering` (a multiplicative correction) → `lse.wholesale_bid_rt(measured_kw=...)` (an additive correction, as in DSO+T).


## Not used

The following support one device serving several products at once (energy plus regulation or reserves) with delivery penalties, or informational market rounds. DSO+T and the current redesign are energy-only, so they would be scope creep for now:
- `AbstractPenaltyModel`
- `AbstractFlexibilityLedger`
- `AbstractDispatchOptimizer` / `AbstractDeliveryValueCalculator`
- `AbstractCommandArbiter`
- `AbstractPriceForecastService`

The uncertainty and event-forecast abstractions are the next candidates, when the statistical stubs or the water heater need them.


## New in agent_redesign (no curve_and_agent equivalent)

Abstraction | Purpose
-- | --
`FlexibilityEnvelope`, `PowerCut` | Multi-period flexibility: x_{t+1} = A x_t + B q_t + w, with power limits, hard physical limits, soft customer requirements on an output y = C x, and state-dependent power limits. Built by `FlexibilityModel.define_envelope`; any planner, bidder or aggregator can work from it.
`MarketHorizon` | The intervals flexibility is defined over (`day_ahead`, `real_time`). curve_and_agent passes `interval_duration` and `planning_horizon` as seconds.
`AmenityMetric`, `resolve_amenity_metric`, `AmenityPoint` | Pluggable amenity metrics per device (HVAC end-of-interval deviation or degree-minutes; EV departure SoC or energy buffer). The flexibility output carries an amenity map.
`IntervalFlexibility`, `DeviceFlexibility` | The flexibility contract for one interval and for a horizon (see above).
`Controller.customer_command`, `DeviceAgent.dispatch_target` | Returning the device to the customer, and protecting a device requirement during DA dispatch.
`ClearedInterval` | One interval of a cleared DA schedule.
`ObservationMode` | Which observer produced an observation.
`scaled_definition` | Lets a physics stub differ from the agent's model (e.g. `{"UA": 1.1}`).
`planner.DevicePlan` | The plan and its jointly feasible box, convertible to bids.


## Cross-cutting differences

Aspect | curve_and_agent | agent_redesign
-- | -- | --
Packaging | Top-level imports (`from abstractions...`, `from data_types...`); not importable as `tesp_support.curve_and_agent`. | A normal package (`tesp_support.agent_redesign`); everything is imported and tested.
What is abstract | Every component is an ABC with one concrete implementation. | ABCs only where devices differ (`Observer`, `Actuator`, `AmenityMetric`, `IntervalFlexibility`, `FlexibilityModel`, `Controller`). Shared behavior is concrete (`DeviceAgent`, `Planner`, `DSO`).
Typing | Untyped `Any` / `Dict[str, Any]` in many interfaces. | Generic type parameters (observation, definition, flexibility, command) and Protocols for structural contracts (`DeviceObservation`, the GridLAB-D connections, `MarketParticipant`).
Time | Float seconds since the simulation epoch. | `datetime` and `timedelta`.
Who drives timing | Each agent steps its own market objects. | The DSO's market phases; agents respond.
Scope | Multi-market, multi-product, penalties, informational clears, settlement. | Retail DA and RT energy markets; billing by the LSE.
Tests | Verify that the code runs (per the curve_and_agent README). | 129 tests, including parity with DSO+T physics and joint-feasibility checks of the planner's box.

Units and sign conventions are the same: kW consumption-positive, $/kWh.


## Gaps worth closing later

- **Uncertainty.** Add p50/p90/p99 fields (or an uncertainty envelope) to `IntervalFlexibility`, and uncertainty to the envelope's limits, when the statistical stubs exist. curve_and_agent's `UncertaintyEnvelope` and `AbstractUncertaintyModel` are a starting point.
- **Event forecasts** (water draws, uncertain EV arrivals). Adopt curve_and_agent's `AbstractEventForecast` idea as another `ForecastBundle` field.
- **`V_stored`** for batteries: read it from the planner LP's duals instead of a separate greedy pass.
- **Agents outside the DSO process.** A `MarketParticipant` proxy over HELICS. curve_and_agent's transport contract (`submit_bid` / `receive_clear`) is the reference.
- **The state machine.** Reconcile the DSO's three phases with curve_and_agent's nine `MarketPhase`s and PySO's `MarketTiming` (open in the DSO Redesign doc).
