# v2 Design Principles

## Use `transitions` State Machines to Manage Timed/Regular Processes
If you have a process that proceeds in an orderly or regular fashion, use a state machine to manage this in code. Drive the state machine forward based on the simulation time and implement callbacks that trigger the appropriate functionality when entering that state. 

For state machines that effectively span multiple software objects (e.g. market operations), each object is responsible for implementing its portion of that state machine appropriately.

## Use PySO as Base Class for DSO and TSO

## Use Python `datetime` objects to represent time
As much as possible, represent time using Python's `datetime` objects. They take care of all the time math, DST transitions, and string representation. 
