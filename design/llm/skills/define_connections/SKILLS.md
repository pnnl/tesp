---
name: define_connections
description: Generate the connections JSON file based on the GridLAB-D and agent connection definitions.
---

# Create GLD Interface Definition

## Purpose
This skill matches the interfaces defined in the GridLAB-D and agent interface definitions and writes them out to a JSON.

## When to use
Perform this skill when prompted to connect the interfaces between GridLAB-D and agents controlling devices being modeled in GridLAB-D. This requires that the interface definition files already exist for both GridLAB-D and the agents.

## Instructions
1. Read the GridLAB-D interface definition file. This should have been created by a previous step and exist as a JSON file on disk next to the GridLAB-D model file (.glm).
2. Read the interface definition file. This should have been created by a previous step and exist as a JSON file on disk next to the GridLAB-D model file.
3. Based on the definitions provided in these files, match the appropriate inputs and outputs between GridLAB-D and the agents.
4. Write a connections file to disk using the format provided in the example. Place this file in the "llm-produced outputs" directory.

## Constraints


## Examples
GridLAB-D interface definition:
```json
{
  "federate name": "gld",
  "inputs": [
    {
      "object name": "waterheater_1",
      "parameter name": "tank_setpoint",
      "data type": "double",
      "unit": "degF",
      "description": "The setpoint for the water heater tank thermostat",
      "required": true
    },
    {
      "object name": "waterheater_2",
      "parameter name": "tank_setpoint",
      "data type": "double",
      "unit": "degF",
      "description": "The setpoint for the water heater tank thermostat",
      "required": true
    }
  ],
  "outputs": [
    {
      "object name": "waterheater_1",
      "parameter name": "actual_load",
      "data type": "double",
      "unit": "kW",
      "description": "The actual electrical load of the water heater",
    },
    {
      "object name": "waterheater_1",
      "parameter name": "water_demand",
      "data type": "double",
      "unit": "gpm",
      "description": "The water demand of the water heater",
    },
    {
      "object name": "waterheater_1",
      "parameter name": "temperature",
      "data type": "double",
      "unit": "degF",
      "description": "The temperature of the water in the water heater",
    },
    {
      "object name": "waterheater_2",
      "parameter name": "actual_load",
      "data type": "double",
      "unit": "kW",
      "description": "The actual electrical load of the water heater",
    },
    {
      "object name": "waterheater_2",
      "parameter name": "water_demand",
      "data type": "double",
      "unit": "gpm",
      "description": "The water demand of the water heater",
    },
    {
      "object name": "waterheater_2",
      "parameter name": "temperature",
      "data type": "double",
      "unit": "degF",
      "description": "The temperature of the water in the water heater",
    },
  ]
}
```

Agent interface definition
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
Output connection JSON file:

```json
{
    "matches":[
        {
            "output simulator": "gld",
            "output object name": "waterheater_1",
            "output object parameter": "temperature",
            "input simulator": "water_heater_agents",
            "input object name": "water_heater_1_agent",
            "input object parameter": "water temperature"
        },
        {
            "output simulator": "gld",
            "output object name": "waterheater_2",
            "output object parameter": "temperature",
            "input simulator": "water_heater_agents",
            "input object name": "water_heater_2_agent",
            "input object parameter": "water temperature"
        },
        {
            "output simulator": "gld",
            "output object name": "waterheater_1",
            "output object parameter": "water_demand",
            "input simulator": "water_heater_agents",
            "input object name": "water_heater_1_agent",
            "input object parameter": "water usage"
        },
        {
            "output simulator": "gld",
            "output object name": "waterheater_2",
            "output object parameter": "water_demand",
            "input simulator": "water_heater_agents",
            "input object name": "water_heater_2_agent",
            "input object parameter": "water usage"
        },
        {
            "output simulator": "water_heater_agents",
            "output object name": "water_heater_1_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "waterheater_1",
            "input object parameter": "tank_setpoint"
        },
        {
            "output simulator": "water_heater_agents",
            "output object name": "water_heater_2_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "waterheater_2",
            "input object parameter": "tank_setpoint"
        }
    ]
}
```


## Resources
