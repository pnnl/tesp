---
name: gld_meter_association
description: Determine the object that a meter is associated with in a GridLAB-D model.
---

# GridLAB-D Meter Association

## Purpose
This skill is used to identify the specific object in a GridLAB-D model that a given meter is associated with. This may be required when executing other skills or analysis.

## When to use
Use this skill when there is a request to determine which object a specific meter is associated with in a GridLAB-D model.

## Instructions
1. Read the GridLAB-D model file into memory. This may have already happened in a previous step. If the model has not already been read, prompt the user to indicate the file location and load it.
2. Look through the model for object types "meter" and/or "triplex_meter". 
3. Each time one of these objects are found, note the "name" parameter of the meter object.
4. Look through the model at all other objects and find the object with the "parent" parameter matching the "name" of the meter object in question. This object is usually after the meter object in the model file but not always.

## Constraints
No requirements, boundaries, or things to avoid.

## Examples
In the following example, a meter object ("F1_tpm_rt_C50") and the object it is measuring ("F1_H_50") are shown.

```text
object triplex_meter {
     nominal_voltage 124;
     phases CS;
     name F1_tpm_rt_C50;
     groupid F1_rt_meter;
     parent F1_tpm_flatrate_C50;
}

object house {
     name F1_H_50;
     //Residential_2
     parent F1_tpm_rt_C50;
     schedule_skew -267;
     Rroof 33.82;
     Rwall 20.97;
     Rfloor 15.98;
     Rdoors 5;
     Rwindows 2.10;
     airchange_per_hour 1.19;
     hvac_power_factor 0.97;
     cooling_system_type ELECTRIC;
     heating_system_type GAS;
     fan_type ONE_SPEED;
     hvac_breaker_rating 200;
     total_thermal_mass_per_floor_area 3.21;
     motor_efficiency AVERAGE;
     motor_model BASIC;
     cooling_COP 3.76;
     floor_area 1462;
     number_of_doors 2;
     heating_setpoint cooling1*1-10;
}
```

## Resources
No extra resources are required for this skill.