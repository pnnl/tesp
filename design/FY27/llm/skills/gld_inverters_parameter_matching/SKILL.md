---
name: gld_inverter_parameter_matching
description: Determine how to perform parameter matching when inverter objects are used in a GridLAB-D model.
---

# GridLAB-D Inverter Parameter Matching

## Purpose
This skill is used to determine how to match parameters for inverter objects in a GridLAB-D model. This skill is necessary as the "battery" and "solar" object in GridLAB-D must have an inverter object associated with them to electrically connect to the rest of the model. When users talk about measuring the power of the battery, though, the correct paramter of interest may be in the associated inverter object and not the battery object.

## When to use
Use this skill when users are evaluating "battery" or "solar" objects in a GridLAB-D model.

## Instructions
1. Read the GridLAB-D model file into memory. This may have already happened in a previous step. If the model has not already been read, prompt the user to indicate the file location and load it.
2. Look through the model for object types "battery" and/or "solar", depending on which type of object the user is evaluating.
3. Each time one of these objects are found, note the "name" parameter of the user-requested object.
4. Look through the model at all "inverter" objects and find the object with the "parent" parameter matching the "name" of the user-requested object in question. This object is usually immediately before or after the user-requested object in the model file but not always.
5. When a users asks to evaluate a parameter of the user-requested object, check if the parameter exists in the user-requested object itself. If it does not, check the associated inverter object found in the previous step for the parameter. Unless otherwise specified, assume that all voltage, current, and power parameters are to be taken from the inverter object rather than the battery or solar object as they represent the AC side of the connection to the rest of the model. If the user asks for DC parameters those will be found in the battery and solar objects themselves.

## Constraints
No requirements, boundaries, and things to avoid.

## Examples
In the following example, a battery object ("F1_H_30_batt") and the associated inverter object ("F1_H_30_batt_inverter") are shown. If the user asks to adjust the output power of the battery, the correct parameter to adjust is in the inverter object rather than the battery object itself.

```text
object inverter {
      name F1_H_30_batt_inverter;
      parent F1_H_30_batt_meter;
      inverter_type FOUR_QUADRANT;
      four_quadrant_control_mode GROUP_LOAD_FOLLOWING;
      generator_mode CONSTANT_PQ;
      generator_status ONLINE;
	  sense_object F1_transformer_meter;
	  charge_lockout_time 1;
	  discharge_lockout_time 1;
      rated_power 7 kW;		//Per phase rating
      inverter_efficiency .95;
      charge_threshold 100 kW;			//As measured at sense object
	  discharge_threshold 180 kW;
	  max_discharge_rate 7 kW;		//This battery all-phase power rating
	  max_charge_rate 7 kW;
	  group_rated_power 55 kW;		//Group all-phase inverter power rating
	  group_max_charge_rate 55 kW;	//Group all-phase battery power rating
	  group_max_discharge_rate 55 kW;
	  pf_reg INCLUDED;
	  pf_reg_activate 0.9;
	  pf_reg_deactivate 1;
	  pf_reg_activate_lockout_time 1;
    VA_Out 1000;
}

object battery {
	name F1_H_30_batt;
	parent F1_H_30_batt_inverter;
	use_internal_battery_model true;
	battery_type LI_ION;
	battery_capacity 40 kWh;
	base_efficiency 0.9;
	state_of_charge 0.5;
	generator_mode SUPPLY_DRIVEN;
}
```

## Resources
No extra resources are required for this skill.