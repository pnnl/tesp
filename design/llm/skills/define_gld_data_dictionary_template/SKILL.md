---
name: define_gld_data_dictionary_template
description: Create the template file for the GridLAB-D data dictionary.
---

# Defining the GridLAB-D Data Dictionary Template

## Purpose
This skill is used to create the GridLAB-D data dictionary template. GridLAB-D supports many classes with many parameters that are candidates for being used when connecting to other software. To prevent data dictionaries from being millions of lines long, we use a data dictionary template to specify only the relevant objects and parameters. This template is used in a later step, in conjunction with the specific GridLAB-D model, to create the connection between the model and the external software.

## When to use
Use this skill when needing to determine which classes and parameters in a GridLAB-D model are relevant in a given analysis and thus will be used in creating the data dictionary.

## Instructions
1. Use the "empty_data_dictionary.json" in the `resources/data_dictionary_formats` directory to get a list of all candidate class names and parameters for the data dictionary template.
2. Based on the details from the original user prompt, determine what classes need to be populated with parameters.  Look at the files in `resources/gld_object_interfaces` for the available parameters for each class. Agents will need values from both the "input" and "output" section of these files.
3. Clarify with user the specific classes and parameters that are relevant for the analysis to ensure the data dictionary template is accurately populated.
4. Prompt user to ask if there are any other parameters beyond what is needed by the agent that should be included to support monitoring or debugging. Use the files in `resources/gld_object_interfaces` as a reference for available parameters. Only the "output" values should be considered.
5. Write the data dictionary out to a JSON file following the structure of the "empty_data_dictionary.json" template based on the specified classes and parameters that are needed. Place this file in the "llm-produced outputs" directory.


## Constraints
No requirements, boundaries, and things to avoid.

## Examples
The following example shows the GridLAB-D data dictionary that would be created for a scenario where only a water heater agent was present. No extra signal monitoring or debugging parameters are included.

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
      "tank_setpoint",
      "demand",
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

## Resources
None.