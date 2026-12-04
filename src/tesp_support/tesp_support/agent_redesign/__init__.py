# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
"""Redesigned device agents.

Each device agent performs two main tasks:

1. Observe - retrieve the current physical state of the device, either from
   the GridLAB-D object (physics-based, full) or from a stub (light physics
   model or statistical approximation).
2. Define Flexibility - given the observation, project the feasible power
   range, an amenity mapping, and a baseline operating point for each market
   interval.

Customer preference curves and bid curves are formed by device-agnostic
scripts from the flexibility output and are not directly part of the device
agents.

``abstractions.py`` holds what every device agent shares: the observer,
flexibility model, controller and actuator interfaces, the shared types and
forecasts, and ``DeviceAgent``, which runs the market cycle. The HVAC and EV
stubs are built on it. For day-ahead bids, ``planner.py`` plans each device's
schedule over its multi-period ``FlexibilityEnvelope`` and bids a jointly
feasible box around the plan.

The DSO side is split into the three entities of the DSO redesign
(design/DSO_redesign/DSO Redesign.md):

- ``do.py`` - Distribution System Owner/Operator (DO): metering, capacity
  and the network price adder.
- ``mo.py`` - Distribution Market Operator (MO): the retail market.
- ``lse.py`` - Load-Serving Entity (LSE): tariff, wholesale procurement and
  pricing, inflexible load, wholesale bids and billing.

``dso.py`` (``DSO``) composes one of each, hosts the market participants, and
runs the DA and RT markets in explicit phases (open, clear, dispatch).
"""
