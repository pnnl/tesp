# Abstractions Mapping
 Comparing `agent_redesign/abstractions.py` vs. `curve_and_agent/abstractions`

How the shared agent abstractions in [abstractions.py](abstractions.py) (and the planner and DSO pieces that sit next to it) relate to the abstract base classes proposed in [curve_and_agent/abstractions](../curve_and_agent/abstractions/__init__.py): which ones were used, how they were adapted, and what was left out.

*Sources:* 

* the curve_and_agent ABCs, 
  * `curve_and_agent/data_types.py`, 
  * `curve_and_agent/economics/planning_optimizer.py`
  
  curve_and_agent can't be imported inside `tesp_support` (its modules use top-level imports such as `from abstractions...`), so nothing below is inherited from it; it is used as a template for the *agent_redesign* development process.

> **Name clash.** Both packages have a `FlexibilityEnvelope`, with different meanings. curve_and_agent's is the flexibility of **one interval** (Q_min, Q_max, Q_baseline, plus Q_min at 50/90/99% confidence). That corresponds to `IntervalFlexibility` in *agent_redesign*, which defines the **multi-period** flexibility over a whole horizon (a linear state model with limits), which curve_and_agent doesn't have.

```mermaid
  flowchart LR
      F1["F1 Observe"] --> F2["F2 Flexibility"] --> F3["F3 Preference curve"] --> F4["F4 Bid"]
      F4 --> F5["F5 Market comm."] --> F7["F7 Price response"] --> F8["F8 Control translation"] --> F9["F9 Actuate"]
      PO["Planning optimizer"] --> F4
      F6["F6 Ledger"] -.-> F16["F16 Dispatch optimizer"]
      F14["F14 Penalties"] -.-> F15["F15 Delivery value"] -.-> F16
      F16 -.-> ARB["Command arbiter"] -.-> F9
      F11["F11 Main loop / step()"]
      F12["F12 Performance"]
      F13["F13 Reconciliation"]

      classDef adapted fill:#d6ecd9,stroke:#1baf7a
      classDef changed fill:#fde3cf,stroke:#eb6834
      classDef missing fill:#eeeeee,stroke:#999,color:#777
      class F1,F2,F3,F4,F7,F8,F9,PO adapted
      class F5,F11 changed
      class F6,F14,F15,F16,ARB,F12,F13 missing
```
**Green** is adapted, **orange** is replaced by a different design, and **grey** isn't implemented. The dashed path is curve_and_agent's multi-product route to the actuator, which agent_redesign doesn't have.

* **Used and adapted**: the chain from device state to bid and back: observe, estimate flexibility, build a preference curve and bid, respond to price, translate to control, actuate. It's mostly reshaped rather than copied, and each step became its own small component.
* **Changed**: in curve_and_agent each agent calls step() and runs its own market objects. In agent_redesign the DSO calls the agent, and the agent has no clock and no market objects.
* **Left out**: everything for one device serving several products at once: penalties, a flexibility ledger, the dispatch optimizer, the command arbiter, informational clears and settlement. Uncertainty and event forecasts are deferred, not rejected.


| Function | curve_and_agent | agent_redesign | What changed |
|---|---|---|---|
| **F1** Observe | `AbstractSimulatorInterface.read_device_state` returning an `AbstractDeviceState` | `Observer.observe(sim_time)` returning an observation that meets the `DeviceObservation` protocol | Observations hold measurements only. Parameters (UA, COP, capacity) moved to `HVACDefinition` and `EVDefinition`. Time is passed in rather than read from the simulator. |
| **F2** Flexibility | `AbstractDeviceModel.estimate_flexibility` for one interval | `FlexibilityModel.define_flexibility` over a horizon, plus a new `define_envelope` | Covers 48 intervals for DA and 1 for RT. Adds an amenity map and a multi-period envelope. Constraints come from the device definition, not a separate list. |
| **F3** Preference curve | `AbstractPreferenceCurve` | `preference_curve.py` | Split up: curve evaluation stays here, bid sampling moves to `bid_formulation.py`, and amenity cost moves to the device's `AmenityMetric` and the planner. The isoelastic idea is kept. |
| **F4** Bid | inside the agent and preference curve | `bid_formulation.py` (`PreferenceBidder`, `BidConfig`) | Device-agnostic, with any number of bid points. |
| Planning | `AbstractPlanningOptimizer` with branches per device | `planner.Planner` | One LP over the envelope works for every device, and it adds the joint-feasibility box. `V_stored` isn't computed. |
| **F5** Market communication | `AbstractMarketCommunication` (the agent submits) | `dso.MarketParticipant` (the DSO calls the agent) | Direction reversed. No transport and no reconciliation. |
| **F7** Price response | `evaluate_price_response` | `DeviceAgent.clear_rt`, which reads the cleared quantity off the bid with `quantity_at` | Folded into clearing: price → kW → command. |
| **F8** Control translation | `translate_power_to_command` returning a generic `DeviceCommand` | `Controller.command(interval, cleared_kw)` returning typed commands | Uses the response the flexibility model stored on the interval, so control uses the same physics as the bid. Adds `customer_command`. |
| **F9** Actuate | `write_device_command`, returning a `bool` acknowledgement | `Actuator.apply(command)`, returning `None` | Read and write are separate, so they can be swapped independently. |
| **F11** Main loop | `step(current_time)` with nine-phase `MarketObject`s | none: the DSO's three phases per market drive the agent | See "Who drives timing" below. |
| **F6, F14–F16**, arbiter | ledger, penalties, delivery value, dispatch optimizer, `CommandArbiter` | not used | Multi-product scope; energy-only markets don't need them. |
| **F12, F13** | `log_performance`, `reconcile` | not implemented | The LSE bills from DO meter readings. |
| Forecasts | `AbstractDataStreamManager`, continuous and event forecasts, uncertainty model | `ForecastBundle`, `StepForecast`, `WeatherForecast` | Continuous forecasts only, without uncertainty. |

# Device Agent
curve_and_agent's `AbstractDeviceAgent` vs. agent_redesign's `DeviceAgent`:

| `AbstractDeviceAgent` | `DeviceAgent` |
|---|---|
| `initialize(device_params)` | `__init__`, which composes an observer, flexibility model, controller, bidder, actuator, forecasts and an optional planner |
| `register_market`, `spawn_market_cycle` | none: `dso.add_participant` registers the agent with the MO |
| `observe_device_state` | `observe` |
| `estimate_flexibility` | `define_flexibility`, `update` |
| `generate_preference_curve` + `formulate_bid` | `formulate_bid_da` / `formulate_bid_rt` (handed to the bidder; DA goes through the planner if there is one) |
| `evaluate_price_response` | `quantity_at`, called by `clear_rt` and `clear_da` |
| `translate_to_control` | `apply_cleared_quantity` → `controller.command` |
| `log_performance`, `reconcile` | none |
| `step` | none |
| — | new: `dispatch_da`, `dispatch_target`, `release`, `bid_amenity` |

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
