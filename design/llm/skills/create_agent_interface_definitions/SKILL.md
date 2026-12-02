---
name: create_agent_interface_definitions
description: Generate the agent interface definitions based on the specified GridLAB-D model file.
---

# Create Agent Interface Definitions

## Purpose
This skill creates the interface definition for agents to use when interacting with other software. The interface definition is built from agent interface templates which define the available input and output parameters and from the GridLAB-D data dictionary which lists the objects that may need agents. The interface definition template defines the available inputs and outputs for each agent and the GridLAB-D data dictionary provides the names of the specific objects that the agents will interact with.

The interface definition file is used in later stages of the workflow to connect GridLAB-D and other software components.

## When to use
Perform this skill when there is no agent interface definition file in the same directory as the other interface definition files.

## Instructions
1. Read the GridLAB-D data dictionary file into memory. This file should have been generated and written to disk using the "create_gld_model_data_dictionary" skill. This information may already exist in memory.
2. Read the agent interface templates for each agent.
3. Generate the agent interface definitions by combining the agent interface templates with the specific objects listed in the GridLAB-D data dictionary. The primary addition to the template is the inclusion of the actual object names from the data dictionary. Place this file in the "llm-produced outputs" directory.

## Constraints


## Examples
GridLAB-D data dictionary example:
```json
{
    "climate":[
    ],
    "office": [
    ],
    "battery": [
    ],
    "diesel_dg": [
    ],
    "inverter": [
    ],
    "solar": [
    ],
    "capacitor": [
    ],
    "fuse": [
    ],
    "line": [
    ],
    "load": [
    ],
    "meter": [
    ],
    "motor": [
    ],
    "node": [
    ],
    "overhead_line": [
    ],
    "recloser": [
    ],
    "regulator": [
    ],
    "regulator_configuration": [
    ],
    "sectionalizer": [
    ],
    "series_compensator": [
    ],
    "series_reactor": [
    ],
    "substation": [
    ],
    "switch": [
    ],
    "transformer": [
    ],
    "transformer_configuration": [
    ],
    "triplex_line": [
    ], 
    "triplex_load": [
    ],
    "triplex_meter": [
    ],
    "triplex_node": [
    ],
    "underground_line": [
    ],
    "ZIPload": [
    ],
    "evcharger": [
    ],
    "evcharger_det": [
    ],
    "house": [
    ],
    "residential_enduse": [
    ],
    "water_heater": [
      {
        "name": "waterheater_1",
        "parent": "",
        "tank_setpoint": 132.7,
        "water_demand": "large_6*0.99",
        "temperature": 132,
        "actual_load": "",
      },
      {
        "name": "waterheater_2",
        "parent": "",
        "tank_setpoint": 122.3,
        "water_demand": "large_5*0.99",
        "temperature": 132,
        "actual_load": "",
      }
    ],
    "collector": [
    ],
    "group_recorder": [
    ],
    "metrics_collector": [
    ],
    "metrics_collector_writer": [
    ],
    "multi_recorder": [
    ],
    "player": [
    ],
    "recorder": [
    ],
    "violation_recorder": [
    ]
}
```

water_heater_agent_interface_template.json
```json
{
    "federate name": "water_heater_agents",
    "inputs": [
        {
            "name": "water temperature",
            "data type": "float",
            "unit": "°F",
            "description": "Temperature of the water in the water heater",
            "required": true
        },
        {
            "name": "water usage",
            "data type": "float",
            "unit": "gallons per minute",
            "description": "Water usage of the water heater at the current time",
            "required": false
        }
    ],
    "outputs": [
        {
            "name": "water heater load bid",
            "data type": "object",
            "unit": "",
            "description": "Price vs quantity curve describing the price-responsiveness of the water heater."
        },
        {
            "name": "thermostat setpoint",
            "data type": "float",
            "unit": "°F",
            "description": "Setpoint for the thermostat"
        }
    ]
}

```



Combining the two above creates the water heater agent interface definition.

```json
{
  "federate name": "water_heater_agents",
  "inputs": [
    {
      "object name": "waterheater_1_agent",
      "parameter name": " water temperature",
      "data type": "double",
      "unit": "°F",
      "description": "water heater temperature",
      "required": true
    },
    {
      "object name": "waterheater_1_agent",
      "parameter name": " water usage",
      "data type": "double",
      "unit": "gallons per minute",
      "description": "Water usage of the water heater at the current time",
      "required": false
    },
    {
      "object name": "waterheater_2_agent",
      "parameter name": " water temperature",
      "data type": "double",
      "unit": "°F",
      "description": "water heater temperature",
      "required": true
    },
    {
      "object name": "waterheater_2_agent",
      "parameter name": " water usage",
      "data type": "double",
      "unit": "gallons per minute",
      "description": "Water usage of the water heater at the current time",
      "required": false
    },
  ],
  "outputs": [
    {
      "object name": "waterheater_1_agent",
      "parameter name": " water heater load bid",
      "data type": "object",
      "unit": "",
      "description": "Price vs quantity curve describing the price-responsiveness of the water heater."
    },
    {
      "object name": "waterheater_1_agent",
      "parameter name": "thermostat setpoint",
      "data type": "float",
      "unit": "°F",
      "description": "Setpoint for the thermostat"
    },
    {
      "object name": "waterheater_2_agent",
      "parameter name": " water heater load bid",
      "data type": "object",
      "unit": "",
      "description": "Price vs quantity curve describing the price-responsiveness of the water heater."
    },
    {
      "object name": "waterheater_2_agent",
      "parameter name": "thermostat setpoint",
      "data type": "float",
      "unit": "°F",
      "description": "Setpoint for the thermostat"
    }
  ]
}
```


## Resources
