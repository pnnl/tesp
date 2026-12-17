---
name: create_gld_model_interface_definition
description: Generate the "gld_interface_definition.json" file based on the specified GridLAB-D model file.
---

# Create GLD Interface Definition

## Purpose
This skill creates the interface definition for GridLAB-D to use when interacting with other software. The interface definition is built from the data dictionary and the class-specific interface definitions. The interface definition file is used in later stages of the workflow to connect GridLAB-D and other software components.

## When to use
Perform this skill when there is no GridLAB-D interface definition file in the same directory as the other interface definition files and a GridLAB-D data dictionary has been created and written to disk.

## Instructions
1. Read the GridLAB-D data dictionary file into memory. This file should have been generated and written to disk using the "create_gld_model_data_dictionary" skill. This information may already exist in memory.
2. Using the information in the data dictionary, generate the "gld_interface_definition.json" file. To determine if a parameter should be used as an input or output in the interface definition, refer class-specific interface definitions found at the resources folder under `gld_object_interfaces`. If a parameter appears as both an input and an output, it should be included in both sections of the interface definition.
  - The "name" and "parent" parameters are never used as valid input or output connections in and of themselves.
  - The "name" parameter for an object in the data dictionary is used to define the "object name" in the interface definition.
  - Except for the "name" paramter, the values for the parameters in the data dictionary are not used when defining the connection.
3. Write the generated interface definition file to the same directory as the data dictionary file, or to a location specified by the user.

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

Referring to the class-specific interface definitions found in the resources folder under `gld_object_interfaces`, the following would be the expected structure and parameters for each object type in the interface definition.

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


## Resources
