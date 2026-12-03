---
name: connect_agents_to_GLD
description: Create the connections JSON file that links agents to the corresponding GridLAB-D objects based on the interface definitions and data dictionary.
---

# Connect Agents to GLD

## Purpose
This skill is used to define the specific points of interaction between software agents and the corresponding GridLAB-D objects that they control or monitor. This activity consists of building up the the necessary data structures that allow these connections to be made with confidence.

## When to use
Use this skill when you need to establish the connections between software agents and the specific GridLAB-D objects they interact with.

## Instructions
1. Define the GridLAB-D data dictionary template. Because GridLAB-D has many parameters, it is necessary to make an edited list of the parameters that need to be shared.
2. Using the previously defined data dictionary template, define the GridLAB-D data dictionary. This defines the available set of parameters that will be available for connection to the agents.
3. Using the GridLAB-D data dictionary, create the GridLAB-D interface definitions. This defines the specific inputs and outputs for each GridLAB-D object that agents can connect to from a specific GridLAB-D model.
4. From the same GridLAB-D data dictionary, define the agent interface files. We use the GridLAB-D data dictionary to determine what types of agents are needed.
5. Using the GridLAB-D interface definitions and the agent interface files, create the connections JSON file. This file specifies which agents are connected to which GridLAB-D objects and parameters, ensuring that the interactions are correctly mapped.

## Constraints


## Examples


## Resources
