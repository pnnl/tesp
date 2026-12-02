# Trevor's Thoughts
Author: Trevor Hardy

Last Updated: 2 Dec 2026

## Introduction
These are Trevor's thoughts on reviewing the example put together by Jessica in the agent_redesign folder of TESP.

### Defining Flexibility
[`agent_structure.md`](https://github.com/pnnl/tesp/blob/v2/src/tesp_support/tesp_support/agent_redesign/agent_structure.md) defines the output for the flexibility definition as having three components:
    - Power quantity range
    - Corresponding amenity range
    - Baseline operating point

Presumably, these results apply to the next operating period. How is flexibility defined for multi-period bids (like for the DAM)? Chatting with an LLM, here's how it summarized the bid creation for HVAC and EV agents:
>HVAC: For each hour, the model uses the weather and house forecast to simulate temperatures with the HVAC off, determines heating or cooling mode, then finds the power range that meets its comfort metric. It sets a baseline power that would bring the house to the setpoint, and carries the resulting end-of-hour temperature into the next interval. Importantly, each future hour assumes earlier hours ran at their baseline; it does not model strategies like pre-cooling now to coast later. See HVACFlexibilityModel.
>
>EV: The model uses current state of charge, plug-in status, travel schedule, charger limits, and departure energy target to make low-energy and baseline charging trajectories across plugged-in windows. It carries the projected battery state through future departures and trips, then derives each interval’s minimum, maximum, and baseline average power from those trajectories. See EVFlexibilityModel and _WindowPlan.

Looking over the HVAC code, this is what the docstring says is happening and it does show a flaw in how flexibility is expressed across multiple periods. Given that the flexibility for period t+1 depends on the actual state of the HVAC in period t, I'm not sure how we actually express flexibility to the bidding functionality. DSO+t didn't attempt to specifically define the functionality and just had the agent solve an optimization problem given the current forecasts (weather, price, occupancy, etc...). The agent held both the preferences (i.e. slider setting), the forecasts, and the device model so it could perform this optimization.

If we want to keep flexibility as a separate data object that can be passed around to support a variety entities forming bids, we need to think through this more.
