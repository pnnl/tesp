# What is an agent?

Fundamentally, the device agent is responsible for probing the device, retrieving the physical device state, and then using that information to define the agent's available flexibility to bid into the market. 

The customer preference curve and the price/quantity bid curve should not depend on the specific device, and should therefore be separate functions from the agents themselves. So the device agent really only needs to do two things, *1. Observe*, and *2. Define Flexibility*. The output flexibility is then passed to the preference curve script (`preference_curve.py`), whose output goes to the price/quantity bid curve script (`bid_formulation.py`).

After the market clears, the agent also turns its cleared quantity into a device command (a thermostat setpoint, a charge rate). That translation lives in a separate controller, not in Functions 1 and 2 (see [After Clearing: Control Translation](#after-clearing-control-translation)).

In code, every agent is an `abstractions.DeviceAgent` that composes one part per step:

Step | Part (`abstractions.py`) | HVAC | EV
-- | -- | -- | --
1. Observe | `Observer` | `GridLABDHVACObserver`, `PhysicsStubHVACObserver`, `StatisticalStubHVACObserver` | `GridLABDEVObserver`, `PhysicsStubEVObserver`, `StatisticalStubEVObserver`
2. Define Flexibility | `FlexibilityModel` | `HVACFlexibilityModel` | `EVFlexibilityModel`
Preference and bid | `bid_formulation.PreferenceBidder` (device-agnostic) | same | same
Control translation | `Controller` | `HVACSetpointController` | `EVChargeController`
Write to the device | `Actuator` | `GridLABDHVACActuator`, or the physics stub | `GridLABDEVActuator`, or the physics stub

## Agent Function 1: Observe 
*Send signal to device to retrieve current physical state*

### Possible Methods:

 -| Physics-Based (Full) |	Stub
-- | -- | --
Function | reads GridLAB-D object state | "reads" approximate physical model of device or defines statistical approximation
Method | HELICS/FNCS messager to retrieve GridLAB-D Object State	| 1. Agent-based approximation, or <br/> 2. Statistical approximation (i.e., ResStock)

### Required Inputs:

Device |	Observations
-- | --
HVAC | Indoor air temp, COOL/HEAT ON, thermostat setpoint, `hvac_kw` (real power consumption)
Water Heater | 	Tank setpoint, tank temperature (upper/lower), element status, draw rate, `wh_kw` (real power consumption)
EV Charger	| SoC, charge rate, power draw, arrival time
Battery	| SoC, capacity, charge/discharge rate, device temp
PV	| `pv_kw` (real power generation)

Implemented as `HVACObservation` (also the mode, both setpoints, and the mass temperature when the source provides it) and `EVObservation` (also whether the vehicle is plugged in, and the expected departure). Every observation also carries `timestamp`, `source` (GridLAB-D, physics stub or statistical stub), per-field `uncertainty` (statistical stubs only) and `power_kw` (the `abstractions.DeviceObservation` contract).


## Agent Function 2: Define Flexibility 
*Given (1. Observe), define possible operating profile and corresponding amenity*

Contains an approximate physical model of the device to project possible outputs based on the current observed state. True regardless of whether simulation uses full physical model or approximation to perform observations.

### Required Inputs: 

1. Observations,
2. the device definition (fixed constraints, below), and
3. exogenous forecasts, passed in a `ForecastBundle`: weather and house conditions for the HVAC, none for the EV (its travel schedule is part of its definition).

Device |	Definitions/Constraints
-- | --
HVAC	| Slider setting, deadband, thermal mass, fuel type, air exchange
Water Heater	| Tank volume, fuel type, efficiency
EV Charger	| Max/Min power draw, EV capacity, schedule, charge curve, departure requirement
Battery	| Min/Max SoC, charge/discharge efficiency, operating mode (reserve, bill savings, etc.), 
PV	| Array size, generating efficiency, irradiance, etc.

### Outputs:
*Universal regardless of agent device*

One set per interval of the market horizon (48 hourly intervals for the day-ahead market, one 5-minute interval for real time). Powers are averages over the interval, consumption positive (V2G discharge is negative).

For one interval from the observed state (real time), these outputs are exact. Over a multi-hour horizon they are not jointly feasible: each hour's range assumes the earlier hours ran at baseline, so a device cleared at its Q_min hour after hour leaves its comfort band. For day-ahead bids, use the multi-period envelope and planner instead (see [Multi-period flexibility](#multi-period-flexibility-envelope-and-planner)).

Parameter	| Definition
-- | --
Quantity range [Q_min, Q_max] | 	 the minimum and maximum electrical power the device could consume in the upcoming market interval.
Amenity mapping |	A table mapping power levels to an amenity metric (e.g., predicted indoor temperature deviation from setpoint). It spans the device's whole physical range, not only [Q_min, Q_max], so it also shows what leaving the feasible range costs.
Baseline operating point |	The power level the device would consume if it were simply tracking the customer's desired amenity setpoint with no price consideration.

Each interval also reports the device's rated power (`q_capacity_kw`) and whether it offers any flexibility (`is_transactive()`). The `abstractions.IntervalFlexibility` contract converts it to the device-agnostic `bid_formulation.Flexibility` the bid scripts take.


## Separate from Agents: Define Customer Preference
*Parameterized isoelastic curve function*

**Called by device agents, but lives in a separate `preference_curve.py`**

Inputs:
* Customer preference factor $k ∈ [0, 1]$ (0 = full amenity preference, 1 = full financial preference).
* Reference price $P₀$ (e.g., expected/historical average retail price).
* Baseline quantity $Q₀$ from Function 2.

Outputs: A parameterized isoelastic curve function:
*Note: it may be useful to add a scalar to the isoelastic curve function, but this may depend on how sensitive results are in test runs. -Dan*

$Q(P)=Q_0 (P/P_0 )^(−ε)$

where the elasticity ε is derived from k. The mapping k → ε must satisfy:
* $k = 0 ⟹ ε ≈ 0$ (perfectly inelastic; device tracks amenity setpoint regardless of price)
* $k = 1 ⟹ ε = ε_max$ (highly elastic; device aggressively curtails when price is high)

A reasonable mapping is $ε = ε_max · f(k)$ where $f$ is monotonically increasing (linear, exponential, or logistic depending on desired sensitivity).

*Note: unlikely to be linear, but worth including in documentation. -Dan*

As implemented, the curve is a *shifted* isoelastic, $Q(P) = (Q_0 + s)(P/P_0)^{-ε} - s$, which still passes through $(P_0, Q_0)$:
* $s > 0$ keeps the curve responsive when $Q_0$ is zero (an HVAC that's off, an EV that's full), and allows ranges that include negative quantities (V2G, batteries). `min_reference_fraction` sets the smallest $Q_0 + s$ as a fraction of the device's capacity; 0 gives the pure isoelastic curve.
* $f$ is `linear`, `exponential` or `logistic` (`ElasticityShape`).
* $P_0$ is the mean of the price forecast, each interval's own forecast price, or a fixed price (`ReferencePrice`). Real-time bids reuse the $P_0$ of the day-ahead bid for the same hour.
* $k$ comes from `preference_k` in the agent's configuration. Without it, `PreferenceParameters.from_config` falls back to `default_k`; the example passes the device slider.

## Separate from Agents: Bid Formulation
*Create price-quantity bid curve for market submission, based on defined flexibility and customer preference curve*

**Called by device agents, but lives in a separate `bid_formulation.py`**

This can take place in a separate script, as bid formulation is device-agnostic. This also allows easy modification or implementation of a new bid formulation strategy, without having to modify each agent individually. 

`PreferenceBidder` runs both scripts for one device: it builds the preference curves from the agent's `market_flexibility()` and samples them into bids. `BidConfig` sets the bid structure: any number of points, piecewise-linear or step (block) bids, and how the sampling prices are chosen. The agent reads a cleared bid only through `bid_to_quantity`, so it works with any structure.


## After Clearing: Control Translation
*Turn the cleared quantity into a device command*

The cleared quantity is the device's average power over the interval. A `Controller` turns it into a command, using what the flexibility model stored about the interval, and an `Actuator` writes the command (to GridLAB-D, or to the physics stub). Intervals with no flexibility, and `release()`, get the controller's `customer_command`, which leaves the device to the customer.

Device | Controller | Command
-- | -- | --
HVAC | `HVACSetpointController`. Default (`THERMOSTAT_SIMULATION`): simulates the deadband thermostat over the interval and searches for the setpoint whose average power is closest to the cleared quantity without exceeding it. `END_TEMPERATURE`: the exact inverse of the flexibility model, ignoring deadband cycling. | Cooling and heating setpoints (`HVACSetpointCommand`)
EV | `EVChargeController`: finds the charge-rate cap whose delivered energy, along the charge curve, matches the cleared energy; rounds it to the charger's minimum rate or fixed levels without falling below the Q_min path. V2G discharges at a constant rate. | Charge rate (`EVChargeCommand`)

Market cycles (`DeviceAgent`):
* **Real time:** `formulate_bid_rt` → `clear_rt(price)` every interval.
* **Day-ahead only:** `formulate_bid_da` hourly → `clear_da(prices)` → `dispatch_da` every control step. `dispatch_da` re-observes the device and redefines flexibility from the current state, so the command doesn't rely on the day-ahead assumption that earlier hours ran at baseline. The EV never dispatches below its current Q_min.
* **Quantity only:** `apply_cleared_quantity(interval, kW)`.

Inside a simulation, the DSO (`dso.py`) calls these for every hosted agent; see [dso_structure.md](dso_structure.md).


## Previous Work

*This section is the review written before the stubs were built, kept for reference. What was actually built is in [Redesign Decisions](#redesign-decisions); [How the recommendations landed](#how-the-recommendations-landed) maps one to the other.*

Looking first at the HVAC agent, we have a few agent designs to compare and build from as a foundation. They are 1. the original DSOT agent, 2. Trevor's redesign from last FY, and 3. Nathan's AI-agent redesign of the full TESP functionality based on Trevor's curve_and_agent redesign architecture. 

*An AI-summary of the comparison between the original DSOT agent and Trevor's redesign:*

Attribute | hvac_agent.py (original) | 	hvac_new_agent.py (redesign)
-- | -- | --
Structure |	One HVACDSOT class, about 2,600 lines. Every attribute and method sits on self.	| About 18 classes joined by composition: HVACDSOTAgent holds Temperatures, Schedule, Forecasts, Asset and BiddingStrategy. Asset holds State, Structure, AssetModel (with EnvironmentModel inside) and System. BiddingStrategy holds the DA and RT strategies, market interfaces and DSOT4pointBid.
Configuration | 	Constructor takes hvac_dict and house_properties, plus many hard-coded constants (COP and capacity coefficients, latent load fraction 0.3, window-to-wall ratio 0.15, door area 19.5, mass gain fractions 0.5, windowLength=48, R-value limits) | 	A nested config dict, applied by init_class_attributes() (hvac_new_agent.py:52). Unknown keys raise an error and attributes left as None log a warning. Almost all constants come from config.
Modes and types | 	Strings: 'Cooling', 'HEAT_PUMP', 'GAS'	| Enums: ThermostatMode, HeatingSystemType, WindowFrameType and others
Physics	| One large calc_etp_model(). The heat flows and ETP matrices are built inline inside formulate_bid_rt(). | 	Small single-purpose methods: calc_UA/CA/HM/CM, calc_Qh/Qi/Qs/Qa/Qm, calc_all_heat_flows, calc_AEI, simulate_time_step
Logging	| `log.log(model_diag_level, ...)` | 	Standard `logging.getLogger(__name__)`
Docs | 	One very large class docstring listing every attribute |	A docstring per method, a units header, and ASCII diagrams of the ETP model and heat flows
Dead code |	Removed in the redesign: the PuLP linear branch, the unused use_DA_curve / use_leg_clearing flags, commented-out debugging, and eval() on HELICS messages | 	

*Some AI-observations*:

### Physics that changed during the port (probably unintentionally)
* UA no longer includes air infiltration. The original adds Vterm * ac_per_hr (hvac_agent.py:1253), but calc_UA() (hvac_new_agent.py:1017) leaves it out. airchange_per_hour is still read but never used.
* The design cooling capacity formula has different parentheses. In the original, the oversizing and latent factors multiply the whole load, including internal and solar gains (hvac_agent.py:1263). In the new code they only multiply the UA·ΔT term (hvac_new_agent.py:1975).
The heat pump heating capacity isn't rounded. It copies the local, unrounded cooling value (:1983).
The cooling Qh divisor changed from 1 + 0.1 + … (i.e. 1.1) to 1.01 + … (:1420). This looks like a typo.
* solar_heatgain_factor stays at 0. calc_solar_heatgain_factor() is never called during initialization (:710-714). The open-questions document also says the planned rename to total_solar_aperture hasn't been done.
Two window glazing treatments are missing. The WindowGlazingTreatment enum has no LOW_S or HIGH_S (treatments 4 and 5 in the original, hvac_agent.py:1135-1181).
* The forecast eps and latent_factor are never computed. The original sets them at :756 and :2385. In the new code eps stays 0 and latent_factor stays an empty list, so the DA estimates divide by an empty list.
* ProfitMargin_slope is now a config value (0) instead of being derived from slider (hvac_agent.py:766).
* The RT interpolation counter never resets. formulate_da_bid resets RT_minute_count_interpolation on the DA strategy object (:2561), but the RT strategy reads its own copy (:2608). After the first hour, the 0- and 30-minute interpolation branches never run again.

### Functionality not ported yet
* Turning a cleared price into a setpoint: inform_bid and bid_accepted. This is the original's step 4, "market control mapping", and it's the step that actually controls the thermostat.
Clearing a DA bid: set_da_cleared_quantity.
Deciding the thermostat mode and whether the house participates: done in set_air_temp, hvac_agent.py:1880-1891.
* All the HELICS-facing setters (set_temperature, set_hvac_load, set_hvac_state, and so on). helics_topic_map is just a stub.
* The DA sequence. The original runs DA_model_parameters → DA_optimal_quantities → formulate_bid_da. The new code has the pieces but nothing calls them in order or sets optimized_Quantity or TIME.
* Recomputing the RT state before each bid. The original rebuilds capacities, heat flows and A_ETP/B_ETP at the start of every formulate_bid_rt. The new form_rt_bid() assumes the caller has already done this, and the testbed never calls calc_AEI().

### Bugs that stop the new agent from running

#### Construction:
* init_class_attributes() returns None, but its result is assigned to self.agent, self.asset and self.market (:115, :530, :2019). Every later self.agent.temp... call fails.
* HVACDSOTAsset passes its whole dict to init_class_attributes, and that dict contains sub-dicts with keys the class doesn't have, so it raises KeyError.
* Enums and nested classes are instantiated with no arguments: ThermostatMode() (:532), HeatingSystemType() (:1143) and HVACDSOTEnvironmentModel() (:539, :1145).
* HVACDSOTAssetModel reads asset.env_model before it exists. It also uses a fresh, all-zero ETPStructureParams() instead of the structure model's computed one (:1142), so np.linalg.inv(A_ETP) gets a singular matrix.
* HVACDSOTDABiddingStrategy and HVACDSOTRTBiddingStrategy inherit from HVACDSOTBiddingStrategy. They call super().__init__ with the wrong arguments, before self.agent is set (:2153, :2584). If that call worked it would recurse forever, because the parent constructs both children. These should hold a reference to the parent, not inherit from it.
* HVACDSOTSystemModel resets design_cooling_capacity to None after the config has been applied (:1838). calc_heating_COP and calc_cooling_COP assign by index into empty lists, which raises IndexError.
* The testbed config doesn't match the code:
    * structure_model and system_model are nested under asset_model in the config.
    * There's no bidding_strategy key.
    * The config uses windowLength_hr, but the code expects windowLength.
    * window_exterior_transmission_coefficient isn't a declared attribute, so it raises KeyError.
    * The testbed imports a ThermoStatMode that doesn't exist and passes a name= keyword that the constructor doesn't accept.

#### Methods:
* Wrong arguments:
    * Several methods are called on the class instead of an instance (HVACSchedule.get_scheduled_setpoint(...), HVACDSOTSystemModel.calc_cooling_capacity(), and others).
    * calc_Qh receives 5 arguments but takes 4, and calc_Qs() is called with no arguments.
    * change_basepoint passes model_diag_level (0) as the slider argument (:334). That sets flexibility to zero.
* Logic errors:
    * get_scheduled_setpoint compares day_of_week against hour boundaries (:275-287).
    * generate_forecast_times appends the same timestamp every time through the loop (:474).
    * The length check in calc_solar_gain_forecast uses and where it needs or.
* Range checks that can never fire: validate_attributes uses lower > x >= upper (:776-792, :1848). The glazing check is compared against the air-change limits, and the exterior_wall_fraction == 0 branch does nothing.
* Solar gain: sim_time.hour() is called as a method, and 15 * sim_time.utcoffset() multiplies a timedelta (:1755-1758).
* Pyomo model:
    * The variable is declared as hvac_quant but read as quan_hvac (:2416, :2505).
    * obj_rule and formulate_da_bid still compare against the strings 'Cooling', 'Heating' and 'HEAT_PUMP' instead of the enums. The "gas heating → zero bid" shortcut therefore never triggers.
    * self.solver and forecasts.price_forecast don't exist.
* mid_point can be unbound when it reaches the return statements at :405 and :2245.

#### Where the port is faithful
The core algorithms carry over almost line for line:
* the RT 5-point temperature/quantity curve simulation (estimate_hvac_energy_in_rt_period)
* the 4-point RT and DA bid construction
* the DA optimization objective and constraints
* the window R-value and transmission lookups
* the CA, HM and CM formulas
* the solar flux maths

Once the wiring is fixed, these are good places for regression tests against the original.

#### Design Observations
*With Nathan's redesigned agent added for context, additional observations based on the desired structure defined in the first section of this document:*

* **Observation is a swappable component; flexibility is not.** The agent always defines flexibility with its own light physics model, whichever observer produced the state. Only "where did this state come from?" changes between GridLAB-D, the physics stub and the statistical stub.
* **What's measured is kept separate from what's configured.** The current HVACState (data_types.py:21) mixes per-step measurements (air temperature, hvac_on) with fixed house parameters (UA, Ca, COP). Your spec already separates "Observations" from "Definitions/Constraints", and the code should too. Otherwise a statistical stub would have to invent UA values just to fill in an observation.
* **The output carries an amenity map that any device can produce.** The preference-curve and bid-curve scripts are meant to work for every device, so they should only ever see (kW, amenity value, metric name). They should never see anything HVAC-specific.

#### Defining flexibility
* Short-circuit when there's no flexibility. If the mode is OFF, the heating fuel is gas, or the device isn't participating, return q_min = q_max = q_baseline = measured kW. This covers the "gas heating → zero bid" case in DSOT.
* Set the comfort band from the slider: [sp − range_low_limit·slider, sp + range_high_limit·slider]. This is how DSOT does it (hvac_agent.py:912).
Find the most power the unit can draw: Q_cap = capacity(T_out) / COP(T_out) / 3412. The temperature-adjusted COP and capacity functions in HVACModel can be reused as they are.
* Exploit linearity. Hold the HVAC power at an average level q over the interval. Because the ETP model is linear, the end-of-interval indoor temperature is then affine in q: T_end(q) = T_end(0) + s·q. Two simulations, at q = 0 and q = Q_cap, give the whole relationship. From that:
    * q_baseline = the q that ends the interval at the customer setpoint
    * q_min and q_max = the q values that end the interval at the two edges of the comfort band
    * all three are clipped to [0, Q_cap]
* Build the amenity map by sampling (q, T_end(q) − setpoint) on a grid. For this model the map is a straight line, but the table format still works if the statistical stub later produces something non-linear.

I prefer this to the 5-setpoint deadband sweep in HVACModel.estimate_flexibility (device_models.py:480), which in turn ports DSOT formulate_bid_rt, for four reasons:

* The amenity map is monotone. The sweep can come out non-monotone.
Power isn't quantized. With 10 Euler steps the sweep can only produce duty cycles in 10% steps.
* It costs two simulations instead of six.
* It's literally "power level → amenity", which is how your spec phrases it.

I'd still keep the sweep as an optional method="setpoint_sweep" so the results can be checked against DSOT.

#### Things to fix rather than copy
* The current GridLAB-D read path would report every HVAC as OFF.
    * read_hvac_state works out the mode by looking for COOL or HEAT in power_state (gridlabd_interface.py:112). TESP publishes power_state as ON/OFF. DSOT only used it for hvac_on and worked out the mode from air temperature against the setpoint midpoint (hvac_agent.py:1884). As written, the mode is always "off", so flexibility is always zero.
    * It also divides hvac_load by 1000. DSOT treats hvac_load as kW already (hvac_agent.py:1831).
    * I'd confirm the other house property names (Ca, Hm and so on) against the GridLAB-D house_e schema as well.
* Use the original DSOT physics. That means infiltration in UA and the original design-capacity formula, not hvac_new_agent.py, which drops both.
* Leave out power_to_setpoint, setpoint_to_power and update_internal_state. They translate market results into control actions, which is a different step from your two tasks. They should live in a separate control-translation module.
* The statistical stub can't observe mass temperature. The flexibility model should accept mass_temp=None and estimate it, either from the indoor air temperature or by tracking it from step to step.
* Running the stub and the flexibility model on the same ETP gives them a perfect forecast. Stub-mode results will look better than GridLAB-D mode. I'd add an option to perturb the stub's parameters (for example ±10% on UA and CM) so the agent's model isn't exactly the "true" device.
* Decide where the slider belongs. Here the slider sets how wide the comfort band is. If the preference-curve script also uses it (or uses k for the same purpose), the customer's preference gets counted twice. It should be clear which script owns what.
* Fit the output into the existing types. I'd add an optional amenity_map field to the shared FlexibilityEnvelope rather than create a separate type. Existing consumers like PreferenceCurve keep working, and the Q_min_p50/p90/p99 fields are already there for when the statistical stub supplies uncertainty.

#### How the recommendations landed

Recommendation | Status
-- | --
Swappable observers, one flexibility model | Done: `Observer` implementations for GridLAB-D, the physics stub and the statistical stub (placeholder).
Observations separate from definitions | Done: `HVACObservation` / `HVACDefinition`, `EVObservation` / `EVDefinition`.
Device-agnostic amenity map | Done: `(q_kw, amenity)` points plus the metric name and unit; the bid scripts see only `bidding.Flexibility`.
Short-circuit when there's no flexibility | Done differently: the fixed operating point is the modeled power, not the measured kW. That is 0 kW with no equipment for the needed mode or with gas heat, and the setpoint-tracking power when the mode isn't participating.
Comfort band from the slider; exploit linearity | Done as proposed. Q_min/Q_max are generalized to "every power whose comfort violation is within the metric's tolerance of the smallest achievable", which equals the band edges for the end-of-interval metric.
Keep the 5-setpoint sweep as `method="setpoint_sweep"` | Not done.
GridLAB-D read path (`system_mode`, `hvac_load` in kW, property names) | Done in `GridLABDHVACObserver`.
Original DSO+T physics | Done; parity tests pin UA, CA, CM, HM, the solar factor and the design capacities.
Control translation in its own component | Done: `HVACSetpointController` / `EVChargeController` behind the `Controller` interface (classes in the stub modules, not a separate module).
`mass_temp=None` for statistical stubs | Done: the model assumes the mass is at the air temperature.
Perturb the stub's parameters | Done: `parameter_scaling` on both physics stubs.
Decide who owns the slider | **Decided:** the slider sets the comfort band and the comfort weight in the DA planner. **Still to do:** the example also passes the slider as the preference factor k (`default_k=definition.slider`), which sets how steep each hour's bid is. Set `preference_k` in the configuration to make k independent.
Amenity map on a shared `FlexibilityEnvelope` | Done differently: the `abstractions.IntervalFlexibility` contract produces `bidding.Flexibility` for one interval, and the multi-period `abstractions.FlexibilityEnvelope` (a linear state model, not an amenity map) covers the DA horizon. No p50/p90/p99 uncertainty fields yet; add them when the statistical stubs need them.


# Redesign Decisions

### Shared abstractions (`abstractions.py`)
* Both agents are built on `abstractions.DeviceAgent`, which composes an `Observer` (Function 1), a `FlexibilityModel` (Function 2), the `PreferenceBidder`, a `Controller` and an `Actuator`, and runs the market cycle (bid, clear, dispatch, release).
* Forecasts reach the flexibility model in a `ForecastBundle`: weather and house for the HVAC, none for the EV. An agent keeps a default bundle in its `forecasts` attribute, so every agent has the same method signatures and the DSO can bid for all of them alike.
* A new device (water heater, battery, PV) supplies an observation, a definition, an `IntervalFlexibility` dataclass, a `FlexibilityModel`, a `Controller` and its observers/actuators; the market cycle comes for free. The full list of shared parts and the API changes from the refactor are in [dso_structure.md](dso_structure.md#what-abstractionspy-contains).

### Weather and house inputs are separate.
* WeatherForecast holds outdoor temperature, humidity and solar flux. It's shared by every device at a location, and lives in `abstractions.py`.
* HouseForecast holds internal gains and the customer's cooling and heating setpoints. HouseForecast.from_schedule() builds the setpoints from the standard DSO+T thermostat schedule.
* Both work regardless of where the observation came from. If a forecast is finer or coarser than the market interval, the code averages over each interval, and it raises an error if the horizon runs past the end of a forecast.

### The horizon is day-ahead now and real-time later.
* MarketHorizon.day_ahead(t) gives 48 one-hour intervals. `agent.update(sim_time, horizon=None, forecasts=None)` observes the device and then defines flexibility (over the day-ahead horizon by default). You call it every hour, with fresh forecasts either passed in or set on `agent.forecasts`.
* MarketHorizon.real_time(t) gives one 5-minute interval and runs through the same code.
* Each hour's flexibility assumes the earlier hours run at their baseline. Effects that span hours, like pre-cooling and then coasting, aren't modelled. The docstring says so. With a planner, DA bids come from the envelope instead, which does model them (next section).

### Multi-period flexibility: envelope and planner
*Added after the team review of how flexibility is expressed for multi-hour (DA) bids.*

**The problem.** The per-interval outputs (Q_min, Q_max, baseline per hour) don't describe what a device can do over 48 hours, because each hour depends on what the earlier hours did. Measured on the five example houses: putting every hour at its own Q_min leaves the comfort band in 47 of 48 hours, by up to 18.5 °F (by up to 10.6 °F at Q_max). The bids also weren't planned against the price forecast: each hour's curve was anchored at the baseline. DSO+T's agents instead optimized their own schedule against the price forecast, then bid around it.

**Envelope (`abstractions.FlexibilityEnvelope`).** The flexibility data object for multi-period use: a linear state model over the horizon, x_{t+1} = A_t x_t + B_t q_t + w_t, with:
* power limits q_lo ≤ q_t ≤ q_hi;
* physical limits (hard) and customer requirements (soft) on an output y = C x;
* state-dependent power limits ("power cuts").

Any schedule that meets them is feasible for the device, so planners, bidders, aggregators, or entities sending control signals can all work from it. `FlexibilityModel.define_envelope` builds it from the per-interval flexibility.

Device | State and output | Soft requirement | Notes
-- | -- | -- | --
HVAC | [indoor air, mass] temperature; output the indoor temperature at each hour's end | Comfort band from the slider, narrowed by half the deadband on each side (the thermostat swings that far around any setpoint) | Exact two-node ETP over the hour. Mode and heat-pump COP per hour come from the baseline trajectory. Gas heat holds the baseline; no limits while uncontrolled.
EV | Stored energy | Departure target (from the slider for `slider_based`) | Trip energy drained at departure; soc_max as a hard limit. The charge-curve taper becomes power cuts, sampled at the curve's kinks: never above the curve, and within 5% of it. V1G only for now.

**Planner (`planner.Planner`).** One LP per device per DA market, chosen together:
1. **The plan** Q_opt[t]. It minimizes the DSO+T-style objective: slider × normalized price × power + 0.1 × the comfort deviation normalized by the band width, plus a large penalty on soft-limit violations. DSO+T squared the comfort deviation; it is linear here so the problem stays an LP.
2. **A jointly feasible box** [lo_t, hi_t] around the plan. *Every* combination of hourly quantities inside it meets every limit, including the comfort band, and never does worse than the plan where a limit is out of reach. A linear constraint's worst case over a box is at a corner and is linear in the box edges, so this is exact.
3. **A small value on box width** (`flexibility_weight`, default 0.05). A price-optimal plan uses all the comfort margin itself, e.g. coasting to the band edge at the peak, which leaves no box for the market. The weight trades a little of the plan's value for room around it. Width is valued in tiers (every hour gets some before any gets a lot) and weighted toward nearer hours.

Each hour's DA bid then passes through (forecast price, Q_opt[t]) and stays within the box. RT bids anchor on the plan's quantity for the current hour instead of the baseline, so real time doesn't undo pre-cooling or delayed charging. Without a planner, agents bid as before.

**Solver.** Pyomo with the solver PySO uses: `PSST_SOLVER`, default CBC. This needs `coin-or-cbc` (in `pixi.toml`, and now installed in `win-tesp12`); on Windows, `cbc.exe` is in the environment's `Library\bin`, which is on PATH once the environment is activated. Without the solver, the planner logs a warning and falls back to baseline bids. Its tests are skipped.

**Results on the example** (`run_case.py --planner`, 5 houses, 2 days, against per-interval bidding):

Metric | Per-interval | Planner
-- | -- | --
Total bills | $124.54 | $92.45 (−26%)
Load-weighted price | 0.143 $/kWh | 0.114 $/kWh
Congested 5-minute intervals | 103 | 24
Evening (19:00) mean price | 0.243 $/kWh | 0.137 $/kWh
Time above comfort band | 0.2% | 0.3% (worst 1.2 °F)
EV state of charge at departure | 0.95–0.99 | 0.85–0.99 (every target met)
Run time | 28 s | 123 s

EV charging moves from 17:00–21:00 to overnight. EVs now charge to their departure target plus what's cheap, instead of to full on arrival.

**Calibration to check:**
* **`flexibility_weight` (0.05).** It sets how much of the forecast savings to give up for room around the plan. On example house 1: 0 keeps all the savings with almost no box; 0.05 keeps about two-thirds, with a 0.4 kW average box. A box must survive every hour at its edge at once, so it is much narrower than the old per-hour ranges (about 2 kW), which were never jointly feasible.
* **`comfort_gain` (0.1, from DSO+T).** With the linear comfort term, plans tend to go all the way to the band edge when price pays for it.
* **Run time.** About 0.2 s per device per DA market, mostly the CBC process. That is fine for the example; for thousands of devices over a year it needs parallel agents, or an in-process solver (e.g. HiGHS through `PSST_SOLVER`).
* **Herding.** Every EV sees the same price forecast, so they all plan the same cheap hours. All 24 congested intervals in the planner run are on the first night (00:00 and 05:00); the per-interval run's congestion was at 18:00–20:00 on both days and 00:00–03:00 on the first night. The next DA forecast spreads them out, but a planner that knows other devices plan too (or an aggregator over envelopes) would avoid it.

### The amenity metric is configurable.
* HVACFlexibilityModel("end_of_interval_deviation") is the default, measured in °F.
* HVACFlexibilityModel("degree_minutes_outside_band") is the other built-in option, measured in °F·min.
* You can also subclass AmenityMetric for your own research design; there's a test showing one.

### Observers.
* GridLABDHVACObserver reads the GridLAB-D house.
* PhysicsStubHVACObserver runs its own small house model with deadband cycling. parameter_scaling (for example {"UA": 1.1}) makes it differ from the agent's model so the agent isn't predicting a house it knows perfectly.
* StatisticalStubHVACObserver is an interface only until the ResStock data is imported.
* The EV has the same three (`GridLABDEVObserver` reads `evcharger_det`; `PhysicsStubEVObserver` follows the travel schedule; `StatisticalStubEVObserver` is a placeholder). Both physics stubs are also their device's actuator.

### Choices I made that you should check (HVAC)
* The amenity map covers the whole range [0, capacity], not just [Q_min, Q_max]. My first version covered only the feasible range. That made the degree-minutes map all zeros, and the end-of-interval map just repeated the two comfort-band edges every hour. The map now always includes exact points at Q_min, the baseline and Q_max. Points outside the feasible range show what it costs to leave the comfort band. An example for one afternoon hour (the "Penalty" column is degree-minutes outside the band):

Power (kW)	| 0.0	| 1.22 (Q_min)	| 1.66 (baseline)	| 1.92 (Q_max)	| 3.99 (capacity)
-- | -- | -- | -- | -- | -- |
End-of-hour deviation (°F)	| +5.8	| +1.55	| 0.0	| −0.93	| −8.2
Degree-minutes outside band	| 132	| 0	| 0	| 0	| 254

* What counts as feasible. The range is every power level whose comfort violation is within the metric's tolerance of the smallest achievable violation. If the band can't be reached at all, for example starting at 95°F in a 5-minute interval, the range collapses to the least-bad power and the interval is marked comfort_feasible=False.

* The comfort band follows DSO+T: the slider scales range_*_limit, and the cooling and heating bands are kept from overlapping. The deadband is only used for thermostat cycling in the physics stub. Make sure the preference-curve script doesn't apply the slider again.

* Heat pump COP deliberately differs from DSO+T. I use the actual outdoor temperature below 80°F. DSO+T holds its COP curve at the 80°F value for every colder temperature, so its heat pump COP never changes with weather.

#### What I verified and found
* Parity with DSO+T. UA, CA, CM, HM, the solar factor and both design capacities match the original HVACDSOT exactly for gas, heat pump and resistance heating. The test pins those values.
* dsot/hvac_agent.py can't be imported at all. obj_rule is annotated with ConcreteModel, which the file never imports (line 2430). I worked around it only in a throwaway script to get the reference numbers.
* The existing curve_and_agent/gridlabd_interface.py has the problems I suspected. I confirmed them with gridlabd --modhelp, and the new observer avoids all three:
    * hvac_load is already in kW, so the /1000 there is wrong.
    * power_state is only ON/OFF, so the mode it derives is always "off". system_mode is the right property.
    * The capacitance and conductance properties are actually named air_heat_capacity, mass_heat_capacity, mass_heat_coeff and UA, so its reads always fall back to defaults.

### EV agent (`ev_agent_stub.py`)
* **Flexibility from two trajectories per plugged-in window.**
    * Q_min follows the lowest feasible state of charge: charge as late as possible (V2G: discharge as early as possible) while still meeting every departure target. Any schedule at or above Q_min in every interval therefore meets every target.
    * Q_max is charging at the maximum rate from that lowest state. It isn't achievable in every interval at once, because the vehicle stops charging when full.
    * The baseline is uncontrolled charging: full rate from plug-in until full, as in DSO+T `get_uncntrl_ev_load`.
* **Charge curves.** DSO+T assumed a constant charge rate. Here the maximum charging power depends on state of charge. The default is `generic_taper` (full power to 80%, then a linear taper to 20% of full power at 100%; illustrative, not calibrated). `constant` reproduces DSO+T. A vehicle-specific curve can be given in kW or as a fraction of the charger rating, inline or from a .json/.csv file.
* **Departure requirement** (`boundary_cond`, as in DSO+T): `full`, `just_enough` (the reserve plus the trip with a 20% margin), or `slider_based`, which moves from full (slider 0) to just enough (slider 1). If the target can't be reached, Q_min becomes full-rate charging and a warning is logged.
* **Amenity metrics:** `departure_soc` (default, the best state of charge reachable at the next departure) or `energy_buffer` (stored energy above the lowest feasible trajectory).
* **Charger limits:** `min_charge_kw` (e.g. the J1772 6 A minimum) and fixed `charge_levels`; the controller rounds to them without falling below the Q_min path.
* **Scope.** Only home charging is modeled, as in the DSO+T EV agent. The trip energy is drained at departure. The GridLAB-D actuator clips V2G (negative) rates to 0 unless `allow_negative=True`, since `evcharger_det` may not support discharge.
* **No tests of its own yet.** `test_abstractions.py` and `test_dso.py` run it through the market cycle, but its flexibility and controller math aren't pinned the way the HVAC stub's are.


## Bid Formulation Comparison

*How the legacy DSO+T agents (`dsot/*_agent.py`) form their bids, compared while planning a shared bid script.*

| | Battery | EV | HVAC | Water heater |
|---|---|---|---|---|
| **DA Q range** | `[-Rd, Rc]` | `[-Rd, Rc]` (Rd = 0 for V1G) | `[0, hvac_kw]` | `[0, Phw]` |
| **DA anchor** | `(Q_opt[t], f_DA[t])` | same | `(Q_opt[t], price_forecast[t])` | `(Q_opt[t], f_DA_price[t])` |
| **Slope** | `ΔP_fcst / -(Rd+Rc) / slider` | same | `ΔP_fcst / -hvac_kw × (1 + ProfitMargin_slope/100)` | DA: `ΔP_fcst / -(Phw·slider)`; RT: `ΔP_fcst / -Phw × (1 + ProfitMargin_slope/100)` |
| **Deadband (±)** | `degrad_factor × (1 + profit_margin)` | same formula, different units (see §2) | `(ProfitMargin_intercept/100) × ΔP_fcst` | none (code commented out) |
| **Inflexible case** | slider = 0 → vertical bid | slider = 0 or hour in `non_trans_hours` → vertical | Q_min = Q_max → step at max/min forecast prices | Q_min = Q_max → step |
| **Clipping** | none | none | Q to `[0, hvac_kw]`, P to `[0, price_cap]` | Q to `[0, Phw]`, P to `[0, PriceCap]` |
| **RT Q range** | DA range, trimmed by SoC check, then ±Rd around Q_opt | same, ±Rd | Q_min/Q_max from a 5-minute thermal-model (ETP) simulation | from tank-temperature (SOHC) bounds |
| **RT anchor** | line through the DA point; deadband slides to the interpolated Q | same | line through the interpolated Q | line through the DA point; deadband slides to the interpolated Q |
| **Price → quantity** | `from_P_to_Q_battery` (returns discharge as positive) | identical copy, but negated (returns charge as positive) | inline in `bid_accepted` + `set_da_cleared_quantity` | `from_P_to_Q_WH` + `set_da_cleared_quantity` |


### 2. Bugs and inconsistencies to settle before refactoring
These affect whether a straight refactor reproduces old results, so you'll want to decide which ones to keep and which to fix.

* EV divides by zero when slider = 0. EV has interpolation = True, and the RT slope divides by self.slider without checking for zero `ev_agent.py`. Battery has the same expression but interpolation = False, so it never runs it 
battery_agent.py
* V1G EVs never bid flexibly in RT. excursion = self.Rd * 1.0 is 0 for V1G, so RT_fix_four_points_range(bid, Q1-0, Q1+0) shrinks every RT bid to a vertical line `ev_agent.py`. Rc (or Rd + Rc) was probably intended.
* EV Rd can be undefined. If ev_mode is neither 'V1G' nor 'V2G', Rd is never set `ev_agent.py`
* The HVAC slider has no effect on the bid slope. ProfitMargin_slope is computed once in __init__, while price_forecast is still all zeros. The result is 0 for any slider > 0, and 9999 when slider = 0, which multiplies the slope by about 101 
`hvac_agent.py`. 
* Water heater DA and RT curves disagree. The DA slope uses slider; the RT slope ignores it and uses ProfitMargin_slope instead `water_heater_agent.py`.
* Water heater price-to-quantity conversion is broken. from_P_to_Q_WH loops from index 1, so it skips the first segment. It reads BID[idx + 1], which can raise an IndexError at idx = 3. It returns a change in Q rather than the Q itself (it never adds BID[idx][Q]). And because the comparisons are strict, a price exactly on a breakpoint gives 0 
`water_heater_agent.py`. This feeds RT_cleared_quantity, which drives the setpoints in bid_accepted.
* Deadband units don't match.
    * Battery: degrad_factor × 0.001 × (1 + raw profit_margin), about 1.9e-4 $/kWh with the test values `battery_agent.py`
    * EV: fixed 0.008 × (1 + profit_margin/100), about 0.009 $/kWh `ev_agent.py`
    * HVAC: 10% of the forecast price spread `hvac_agent.py`
    * Water heater: 0 `water_heater_agent.py`
* Sign conventions differ. The battery's price-to-quantity function returns discharge as positive, while the EV's returns charge as positive `battery_agent.py` and `ev_agent.py`. The bids themselves all treat consumption (charging) as positive.
* Battery and EV bids aren't clipped, so they can go below $0 or above the price cap. HVAC and the water heater clip both 
`hvac_agent.py` and `water_heater_agent.py`.

### Things to check with the isoelastic approach
All three are now handled in `preference_curve.py` and `bid_formulation.py`:
* ~~Q₀ = 0 breaks the curve.~~ An HVAC that's off or an EV that's full has Q₀ = 0, and Q₀(P/P₀)^-ε is then 0 at every price. **Handled:** the shift s (`min_reference_fraction` > 0, default 0.1) keeps the curve responsive. With `min_reference_fraction` = 0 the interval falls back to a vertical bid at Q₀.
* ~~Batteries and V2G go negative.~~ The isoelastic form only works for positive quantities. **Handled:** s is always at least −Q_min, so every feasible quantity stays above the curve's asymptote −s.
* ~~Four points is a coarse fit.~~ **Handled:** the MO accepts bids with any number of points, and `BidConfig.n_points` sets how many (`pad_to_n_points` still produces exactly n points for fixed-size markets such as the DSO+T 4-point market).

### Proposed refactor of the legacy agents (not applied)

*The two sections below describe moving the legacy DSO+T agents in `dsot/` onto `bid_formulation.py`'s linear path (`build_bid`, `formulate_bid_da`, `DAtoRTInterpolator`, `bid_to_quantity`). The linear path exists, but none of the legacy agents use it yet: they still form and clear their own bids, and the fixes listed under "Behavior Changes" are not in their results.*

#### Existing Public Methods (Signatures Unchanged)

| Agent | Method (unchanged signature) | New body calls |
|---|---|---|
| Battery | `formulate_bid_da(self)`, `formulate_bid_rt(self)` | `formulate_bid_da` / `build_bid` |
| | `bid_accepted(self, current_time)` → `RT_gridlabd_set_P` | `-bid_to_quantity(self.bid_rt, self.RTprice)`, negated to inverter output (discharge positive) |
| | `from_P_to_Q_battery(self, BID, PRICE)` | kept as a wrapper: `-bid_to_quantity(BID, PRICE)` |
| EV | `formulate_bid_da(self)`, `formulate_bid_rt(self)` | `formulate_bid_da` / `build_bid` |
| | `bid_accepted(self, current_time)` | `bid_to_quantity(...)`, charge positive, no negation |
| | `from_P_to_Q_battery(self, BID, PRICE)` | kept as a wrapper: `bid_to_quantity(BID, PRICE)` |
| HVAC | `formulate_bid_da(self)`, `formulate_bid_rt(self, sim_time)` | `formulate_bid_da` / `build_bid` (or `zero_bid`) |
| | `bid_accepted(self, sim_time)` | the inline price-curve block becomes `bid_to_quantity(self.bid_rt, self.cleared_price)` |
| | `set_da_cleared_quantity(self, BID, PRICE)` | wrapper: `bid_to_quantity` |
| WH | `formulate_bid_da(self)`, `formulate_bid_rt(self, sim_time)` | `formulate_bid_da` / `build_bid` |
| | `inform_bid_rt(self, RTprice)`, `inform_bid_da(self, DAprices)` | `bid_to_quantity` (fix #6) |
| | `from_P_to_Q_WH(self, BID, PRICE)`, `set_da_cleared_quantity(self, BID, PRICE)` | wrappers: `bid_to_quantity` |

If anything outside the agents reads `RT_minute_count_interpolation` or `previous_Q_RT` directly, keep them as properties that point at `self.rt_interp`.

#### Behavior Changes and Checks

These bug fixes would change results on purpose, so a regression run wouldn't match the old output exactly:

* HVAC slope (fix #4): the slope now depends on the slider. Before, it was effectively -ΔP/hvac_kw for any slider above 0, so low-slider houses will now bid more steeply.
* Battery deadband (fix #7): profit_margin is now divided by 100 to match the EV. With your test values, the battery deadband grows about 1.5× (×1.07 instead of ×8.2 on a 0.001-scaled factor), so it's still small. If you'd rather keep the battery's raw units, drop the /100.
* V1G EVs (fix #2): they now bid flexibly in RT. Before, every RT bid collapsed to a vertical line.
* Flat forecasts and slider = 0: both now produce an explicit vertical bid. Before, they gave a near-vertical line (WH used a 0.001 slider) or a division by zero (EV).
* Water heater interpolation: the interpolator now advances every interval. Before, it only advanced when the DA quantity was inside `(Q_min, Q_max]`, so the ramp will look slightly different after the tank hits a bound.

The checks I'd run first:

* Call validate_bid on every DA and RT bid in a 24-hour run for each agent (build_bid already raises on a bad bid).
* For each agent, confirm that bid_to_quantity(bid, P_ref) returns q_base when there's no deadband.
* Compare the old and new DA bids with the HVAC slider set to 1.0 and the battery profit_margin fix turned off. Those two settings undo the main intended changes, so if anything else differs, it's an unintended regression.