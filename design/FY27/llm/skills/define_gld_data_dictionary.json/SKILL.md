---
name: define_gld_data_dictionary
description: Create the GridLAB-D data dictionary based on the data dictionary template and the specific GridLAB-D model.
---

# Define GridLAB-D Data Dictionary

## Purpose
This skill is used to create the GridLAB-D data dictionary based on the data dictionary template and the specific GridLAB-D model. The data dictionary specifies which classes and parameters in the model are relevant for the analysis and the GridLAB-D model provides the values for these parameters. The resulting data dictionary provides all the necessary information to support connection definition to other software at a later stage.

## When to use
Use this skill when needing to create the GridLAB-D data dictionary for a specific model based on the data dictionary template.

## Instructions
1. Read the GridLAB-D model file into memory. This may have already happened in a previous step. If the model has not already been read, prompt the user to indicate the file location and load it.
2. Read the data dictionary template into memory. This template specifies the classes and parameters that are relevant for the analysis and may have previously happened.
3. For each class in the data dictionary template that at least one parameter is specified, look for objects of that class in the GridLAB-D model. When one is found, an instance of that object to the appropriate list in the data dictionary, including only the parameters specified in the template and the values specified in the models. Repeat this process for all relevant classes and objects in the model. If a parameters specified in the template is not present in the model, include it in the data dictionary with an empty value.
4. Once all relevant objects have been added to the data dictionary, write the resulting data dictionary to a JSON file for later use. Place this file in the "llm-produced outputs" directory.

## Constraints
No requirements, boundaries, and things to avoid.

## Examples
GridLAB-D model example:
```text
 object waterheater {
          schedule_skew 4326;
          heating_element_capacity 4.5 kW;
          tank_setpoint 132.7;
          temperature 132;
          thermostat_deadband 7.8;
          location INSIDE;
          tank_UA 3.7;
          demand large_6*0.99;
          tank_volume 50;
     };
object waterheater {
          schedule_skew 1406;
          heating_element_capacity 5.0 kW;
          tank_setpoint 122.3;
          temperature 132;
          thermostat_deadband 5.5;
          location INSIDE;
          tank_UA 3.7;
          demand large_5*0.99;
          tank_volume 60;
     };
```

Data dictionary template example:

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
      "name",
      "parent",
      "lower_tank_setpoint",
      "upper_tank_setpoint",
      "water_demand",
      "temperature",
      "actual_load"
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

Resulting data dictionary example:  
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
        "demand": "large_6*0.99",
        "temperature": 132,
        "actual_load": "",
      },
      {
        "name": "waterheater_2",
        "parent": "",
        "tank_setpoint": 122.3,
        "demand": "large_5*0.99",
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

## Resources
No extra resources are required for this skill.