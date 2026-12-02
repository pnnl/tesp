# Connection-Creation Test Results
Author: Trevor Hardy

Last Update: 2 Dec 2026

## Summary
Using the defined skills, templates, and GridLAB-D object definitions, the agent was able to successfully create the connections file needed with a simple prompt. The agent correctly found the linkages between batteries and inverters and asked clarifying questions of the user as directed in the skills. The resulting connections described in "connections.json" are imperfect but these imperfections are entirely a result of ambiguity present in GridLAB-D (e.g. two thermostat setpoints, command enumarations mis-matched). These imperfections can be mitigated in code and likely somewhat through improvements in the skill and GLD object parameter definitions.


## Prompt
```text
Using the skills in the tesp/design/llm/ folder, I would like to create a connections JSON using the "50_house" GridLAB-D model where agents are used to control the HVACs and batteries in the model.
```

## Running and Interactions
Excerpts from the coding agent running

>The workflow centers on connect_agents_to_GLD, which orchestrates the steps: the data dictionary template, the data dictionary, the GLD interface definition, the agent interface definition, and then the connections. Next I'll read the templates, the resources, and the glm.
>
>The workflow runs from the data dictionary template through the GLD and agent interface definitions to connections. I'm reading the agent templates, resource interface files, and the model next.

>I'm noting that the battery interface definition is malformed, since it's missing an opening brace. Its inputs are state_of_charge and battery_load, and it has no P_Out of its own. Power parameters should come from the inverter, so next I'm checking the house outputs like hvac_load, system_mode, and cooling_setpoint, along with the inverter's inputs.
>
>Now I'm checking the inverter's inputs and outputs to finish lining up the house-side parameters.

>I'm checking whether every house has a name and whether a cooling setpoint is present. The houses are set up with gas heating and electric cooling, so I'm working out which GLD inputs the HVAC agent's thermostat setpoint should map to, and that mapping looks ambiguous. I'm also tracing where the HVAC state comes from, which seems to be the system mode.
>
> "I'm weighing how the battery's commanded power should map onto the inverter output, since GLD reports P_Out as a VA value and the sign convention looks reversed. The agent expects a float in kW, so I'm checking whether VA_Out or P_Out fits better and noting the units and sign mismatch to raise with the user.
>
> I'm now going to ask the user to clarify the specific classes and parameters, as the skill calls for, and I'll propose sensible defaults. I also want to flag that the inverter's control mode is GROUP_LOAD_FOLLOWING, which would need to be CONSTANT_PQ for the commanded P_Out to take effect. After that I'll check the simple test files and names.json to confirm the connection format.

> The template skill says I should check with the user about the classes and parameters first. I'll put the key mapping decisions into a single form so they can answer everything at once.
>
>I've got the full picture: 50 houses and 10 batteries, each with an inverter parent. A few mappings are ambiguous and the skill calls for confirming them with you, so I'll ask before generating anything.

- The agent then asked the following clarifying questions (as defined in the skills):
    1. "HVAC agent 'thermostat setpoint' maps to which house parameter(s)?"
        - "cooling_setpoint only" (electric cooling)
        - **Both "cooling_setpoint" and "heating_setpoint"**
        - "heating setpoint" only
    2. "HVAC agent 'HVAC power (kW)' come from?  
        - **house.hvac_load (double, kW)**
        - house.cooling_demand (double, kW)
    3. Battery agent 'battery power' input comes from 
        - **inverter.P_Out (AC, double)**
        - inverter.VA_Out (AC, complex)
        - battery.battery_load (AC, double W)
    4. Battery agent 'state of charge' comes from 
        - **battery.state_of_charge**
        - inverter.battery_soc
    5. Any extra GLD output parameters to include for monitoring/debugging? 

>I'm checking the GLD input and output counts against the house, battery, and inverter ports, and they add up to 170 and 220. Some inputs, including system_mode and battery state_of_charge, are marked required but have nothing connected, so I'm considering whether to drop the required flag on those.
>
>I'm weighing whether the unconnected required inputs, system_mode and battery state_of_charge, could mislead, and I'm leaning toward a brief mention rather than changing the flags. Then I'll clean up the session script and register connections.json as an artifact.


## Final Outputs

>I've created the connections file for the 50_houses model. Every input and output named in it exists in the interface definition files, which a check in the generator script confirms. Nothing has been run in a co-simulation yet.
>
>I followed the `connect_agents_to_GLD` workflow, and each step's output is saved in "mapping test with model/":
>
>1. "gld_data_dictionary_template.json" lists the parameters needed for `house`, `battery` and `inverter`.
>2. "gld_data_dictionary.json" holds the 50 houses, 10 batteries and the 10 inverters attached to those batteries.
>3. "gld_interface_definition.json" defines GridLAB-D's 170 inputs and 220 outputs.
>4. "hvac_agent_interface_definition.json" and "battery_agent_interface_definition.json" define the agents, named like `F1_H_1_agent` and `F1_H_2_batt_agent`.
>5. "connections.json" has 330 matches:
>   - Each house (6 matches): 
       - `hvac_load` → "HVAC power", 
       - `system_mode` → "HVAC state", 
       - both `cooling_setpoint` and `heating_setpoint` → "thermostat setpoint",
       -  agent's "thermostat setpoint" → both setpoints.
>   - Each battery (3 matches): 
        - `battery.state_of_charge` → "state of charge", 
        - `inverter.P_Out` → "battery power",
        - "commanded power" → `inverter.P_Out.` The inverter skill puts AC power on the inverter, not the battery.

>These issues will matter before running it:
>
>- **The batteries won't follow agent commands yet.** All 10 inverters use four_quadrant_control_mode GROUP_LOAD_FOLLOWING, which ignores P_Out. They need CONSTANT_PQ for "commanded power" to take effect.
>- **Units and signs differ between agents and GridLAB-D.** Agent power is in kW with charging positive, while P_Out is in VA with generation positive. Agent state of charge is in %, while GridLAB-D uses per-unit (0–1). These need conversion in the agent or the HELICS config.
>- **Two values feed one agent input.** Because you chose both setpoints, cooling and heating setpoint both feed the agent's single "thermostat setpoint" input, so it needs a rule for handling two values. In this model heating is gas and cooling is electric.
>- **Some GridLAB-D inputs are marked required but have nothing connected.** house.system_mode and battery.state_of_charge are listed as inputs in the class definitions, so they're in the GridLAB-D interface definition. No agent writes to them.
>
>I also found problems in the existing source files: [_Ed: The JSONs have been corrected._]
>
>- "gld_battery_interface_definition.json" is invalid JSON; it's missing a { in the outputs section.
>- "hvac_agent_interface_template.json" has a trailing comma.
>- The skill examples put a leading space in parameter names (e.g. " water temperature"), which I left out of the generated files.
>
>The generator handles the first two in memory but I haven't fixed the files themselves. It's saved in the session folder as files/gen_connections.py, so you can re-run it if the templates change.


Output file contents
```json
{
    "matches": [
        {
            "output simulator": "gld",
            "output object name": "F1_H_1",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_1_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_1",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_1_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_1",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_1_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_1",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_1_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_1_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_1",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_1_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_1",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_2",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_2_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_2",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_2_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_2",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_2_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_2",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_2_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_2_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_2",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_2_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_2",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_3",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_3_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_3",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_3_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_3",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_3_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_3",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_3_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_3_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_3",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_3_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_3",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_4",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_4_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_4",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_4_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_4",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_4_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_4",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_4_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_4_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_4",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_4_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_4",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_5",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_5_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_5",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_5_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_5",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_5_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_5",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_5_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_5_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_5",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_5_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_5",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_6",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_6_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_6",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_6_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_6",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_6_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_6",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_6_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_6_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_6",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_6_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_6",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_7",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_7_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_7",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_7_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_7",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_7_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_7",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_7_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_7_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_7",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_7_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_7",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_8",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_8_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_8",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_8_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_8",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_8_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_8",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_8_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_8_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_8",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_8_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_8",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_9",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_9_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_9",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_9_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_9",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_9_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_9",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_9_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_9_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_9",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_9_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_9",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_10",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_10_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_10",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_10_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_10",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_10_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_10",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_10_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_10_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_10",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_10_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_10",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_11",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_11_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_11",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_11_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_11",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_11_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_11",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_11_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_11_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_11",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_11_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_11",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_12",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_12_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_12",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_12_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_12",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_12_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_12",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_12_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_12_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_12",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_12_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_12",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_13",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_13_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_13",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_13_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_13",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_13_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_13",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_13_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_13_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_13",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_13_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_13",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_14",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_14_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_14",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_14_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_14",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_14_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_14",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_14_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_14_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_14",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_14_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_14",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_15",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_15_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_15",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_15_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_15",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_15_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_15",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_15_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_15_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_15",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_15_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_15",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_16",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_16_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_16",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_16_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_16",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_16_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_16",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_16_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_16_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_16",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_16_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_16",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_17",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_17_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_17",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_17_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_17",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_17_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_17",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_17_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_17_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_17",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_17_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_17",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_18",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_18_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_18",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_18_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_18",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_18_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_18",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_18_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_18_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_18",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_18_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_18",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_19",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_19_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_19",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_19_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_19",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_19_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_19",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_19_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_19_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_19",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_19_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_19",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_20",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_20_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_20",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_20_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_20",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_20_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_20",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_20_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_20_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_20",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_20_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_20",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_21",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_21_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_21",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_21_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_21",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_21_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_21",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_21_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_21_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_21",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_21_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_21",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_22",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_22_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_22",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_22_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_22",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_22_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_22",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_22_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_22_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_22",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_22_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_22",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_23",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_23_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_23",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_23_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_23",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_23_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_23",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_23_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_23_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_23",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_23_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_23",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_24",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_24_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_24",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_24_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_24",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_24_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_24",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_24_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_24_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_24",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_24_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_24",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_25",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_25_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_25",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_25_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_25",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_25_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_25",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_25_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_25_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_25",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_25_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_25",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_26",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_26_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_26",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_26_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_26",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_26_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_26",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_26_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_26_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_26",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_26_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_26",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_27",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_27_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_27",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_27_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_27",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_27_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_27",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_27_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_27_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_27",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_27_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_27",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_28",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_28_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_28",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_28_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_28",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_28_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_28",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_28_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_28_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_28",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_28_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_28",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_29",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_29_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_29",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_29_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_29",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_29_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_29",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_29_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_29_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_29",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_29_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_29",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_30",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_30_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_30",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_30_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_30",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_30_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_30",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_30_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_30_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_30",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_30_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_30",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_31",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_31_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_31",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_31_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_31",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_31_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_31",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_31_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_31_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_31",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_31_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_31",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_32",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_32_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_32",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_32_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_32",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_32_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_32",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_32_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_32_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_32",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_32_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_32",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_33",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_33_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_33",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_33_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_33",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_33_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_33",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_33_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_33_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_33",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_33_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_33",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_34",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_34_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_34",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_34_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_34",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_34_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_34",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_34_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_34_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_34",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_34_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_34",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_35",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_35_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_35",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_35_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_35",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_35_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_35",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_35_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_35_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_35",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_35_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_35",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_36",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_36_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_36",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_36_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_36",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_36_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_36",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_36_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_36_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_36",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_36_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_36",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_37",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_37_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_37",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_37_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_37",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_37_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_37",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_37_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_37_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_37",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_37_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_37",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_38",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_38_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_38",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_38_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_38",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_38_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_38",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_38_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_38_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_38",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_38_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_38",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_39",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_39_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_39",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_39_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_39",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_39_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_39",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_39_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_39_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_39",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_39_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_39",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_40",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_40_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_40",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_40_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_40",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_40_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_40",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_40_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_40_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_40",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_40_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_40",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_41",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_41_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_41",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_41_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_41",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_41_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_41",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_41_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_41_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_41",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_41_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_41",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_42",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_42_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_42",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_42_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_42",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_42_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_42",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_42_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_42_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_42",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_42_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_42",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_43",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_43_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_43",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_43_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_43",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_43_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_43",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_43_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_43_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_43",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_43_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_43",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_44",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_44_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_44",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_44_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_44",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_44_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_44",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_44_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_44_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_44",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_44_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_44",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_45",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_45_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_45",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_45_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_45",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_45_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_45",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_45_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_45_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_45",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_45_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_45",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_46",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_46_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_46",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_46_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_46",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_46_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_46",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_46_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_46_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_46",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_46_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_46",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_47",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_47_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_47",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_47_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_47",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_47_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_47",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_47_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_47_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_47",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_47_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_47",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_48",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_48_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_48",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_48_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_48",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_48_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_48",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_48_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_48_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_48",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_48_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_48",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_49",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_49_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_49",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_49_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_49",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_49_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_49",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_49_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_49_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_49",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_49_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_49",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_50",
            "output object parameter": "hvac_load",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_50_agent",
            "input object parameter": "HVAC power"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_50",
            "output object parameter": "system_mode",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_50_agent",
            "input object parameter": "HVAC state"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_50",
            "output object parameter": "cooling_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_50_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_50",
            "output object parameter": "heating_setpoint",
            "input simulator": "hvac_agents",
            "input object name": "F1_H_50_agent",
            "input object parameter": "thermostat setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_50_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_50",
            "input object parameter": "cooling_setpoint"
        },
        {
            "output simulator": "hvac_agents",
            "output object name": "F1_H_50_agent",
            "output object parameter": "thermostat setpoint",
            "input simulator": "gld",
            "input object name": "F1_H_50",
            "input object parameter": "heating_setpoint"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_2_batt",
            "output object parameter": "state_of_charge",
            "input simulator": "battery_agents",
            "input object name": "F1_H_2_batt_agent",
            "input object parameter": "state of charge"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_2_batt_inverter",
            "output object parameter": "P_Out",
            "input simulator": "battery_agents",
            "input object name": "F1_H_2_batt_agent",
            "input object parameter": "battery power"
        },
        {
            "output simulator": "battery_agents",
            "output object name": "F1_H_2_batt_agent",
            "output object parameter": "commanded power",
            "input simulator": "gld",
            "input object name": "F1_H_2_batt_inverter",
            "input object parameter": "P_Out"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_5_batt",
            "output object parameter": "state_of_charge",
            "input simulator": "battery_agents",
            "input object name": "F1_H_5_batt_agent",
            "input object parameter": "state of charge"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_5_batt_inverter",
            "output object parameter": "P_Out",
            "input simulator": "battery_agents",
            "input object name": "F1_H_5_batt_agent",
            "input object parameter": "battery power"
        },
        {
            "output simulator": "battery_agents",
            "output object name": "F1_H_5_batt_agent",
            "output object parameter": "commanded power",
            "input simulator": "gld",
            "input object name": "F1_H_5_batt_inverter",
            "input object parameter": "P_Out"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_10_batt",
            "output object parameter": "state_of_charge",
            "input simulator": "battery_agents",
            "input object name": "F1_H_10_batt_agent",
            "input object parameter": "state of charge"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_10_batt_inverter",
            "output object parameter": "P_Out",
            "input simulator": "battery_agents",
            "input object name": "F1_H_10_batt_agent",
            "input object parameter": "battery power"
        },
        {
            "output simulator": "battery_agents",
            "output object name": "F1_H_10_batt_agent",
            "output object parameter": "commanded power",
            "input simulator": "gld",
            "input object name": "F1_H_10_batt_inverter",
            "input object parameter": "P_Out"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_15_batt",
            "output object parameter": "state_of_charge",
            "input simulator": "battery_agents",
            "input object name": "F1_H_15_batt_agent",
            "input object parameter": "state of charge"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_15_batt_inverter",
            "output object parameter": "P_Out",
            "input simulator": "battery_agents",
            "input object name": "F1_H_15_batt_agent",
            "input object parameter": "battery power"
        },
        {
            "output simulator": "battery_agents",
            "output object name": "F1_H_15_batt_agent",
            "output object parameter": "commanded power",
            "input simulator": "gld",
            "input object name": "F1_H_15_batt_inverter",
            "input object parameter": "P_Out"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_20_batt",
            "output object parameter": "state_of_charge",
            "input simulator": "battery_agents",
            "input object name": "F1_H_20_batt_agent",
            "input object parameter": "state of charge"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_20_batt_inverter",
            "output object parameter": "P_Out",
            "input simulator": "battery_agents",
            "input object name": "F1_H_20_batt_agent",
            "input object parameter": "battery power"
        },
        {
            "output simulator": "battery_agents",
            "output object name": "F1_H_20_batt_agent",
            "output object parameter": "commanded power",
            "input simulator": "gld",
            "input object name": "F1_H_20_batt_inverter",
            "input object parameter": "P_Out"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_25_batt",
            "output object parameter": "state_of_charge",
            "input simulator": "battery_agents",
            "input object name": "F1_H_25_batt_agent",
            "input object parameter": "state of charge"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_25_batt_inverter",
            "output object parameter": "P_Out",
            "input simulator": "battery_agents",
            "input object name": "F1_H_25_batt_agent",
            "input object parameter": "battery power"
        },
        {
            "output simulator": "battery_agents",
            "output object name": "F1_H_25_batt_agent",
            "output object parameter": "commanded power",
            "input simulator": "gld",
            "input object name": "F1_H_25_batt_inverter",
            "input object parameter": "P_Out"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_30_batt",
            "output object parameter": "state_of_charge",
            "input simulator": "battery_agents",
            "input object name": "F1_H_30_batt_agent",
            "input object parameter": "state of charge"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_30_batt_inverter",
            "output object parameter": "P_Out",
            "input simulator": "battery_agents",
            "input object name": "F1_H_30_batt_agent",
            "input object parameter": "battery power"
        },
        {
            "output simulator": "battery_agents",
            "output object name": "F1_H_30_batt_agent",
            "output object parameter": "commanded power",
            "input simulator": "gld",
            "input object name": "F1_H_30_batt_inverter",
            "input object parameter": "P_Out"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_35_batt",
            "output object parameter": "state_of_charge",
            "input simulator": "battery_agents",
            "input object name": "F1_H_35_batt_agent",
            "input object parameter": "state of charge"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_35_batt_inverter",
            "output object parameter": "P_Out",
            "input simulator": "battery_agents",
            "input object name": "F1_H_35_batt_agent",
            "input object parameter": "battery power"
        },
        {
            "output simulator": "battery_agents",
            "output object name": "F1_H_35_batt_agent",
            "output object parameter": "commanded power",
            "input simulator": "gld",
            "input object name": "F1_H_35_batt_inverter",
            "input object parameter": "P_Out"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_40_batt",
            "output object parameter": "state_of_charge",
            "input simulator": "battery_agents",
            "input object name": "F1_H_40_batt_agent",
            "input object parameter": "state of charge"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_40_batt_inverter",
            "output object parameter": "P_Out",
            "input simulator": "battery_agents",
            "input object name": "F1_H_40_batt_agent",
            "input object parameter": "battery power"
        },
        {
            "output simulator": "battery_agents",
            "output object name": "F1_H_40_batt_agent",
            "output object parameter": "commanded power",
            "input simulator": "gld",
            "input object name": "F1_H_40_batt_inverter",
            "input object parameter": "P_Out"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_45_batt",
            "output object parameter": "state_of_charge",
            "input simulator": "battery_agents",
            "input object name": "F1_H_45_batt_agent",
            "input object parameter": "state of charge"
        },
        {
            "output simulator": "gld",
            "output object name": "F1_H_45_batt_inverter",
            "output object parameter": "P_Out",
            "input simulator": "battery_agents",
            "input object name": "F1_H_45_batt_agent",
            "input object parameter": "battery power"
        },
        {
            "output simulator": "battery_agents",
            "output object name": "F1_H_45_batt_agent",
            "output object parameter": "commanded power",
            "input simulator": "gld",
            "input object name": "F1_H_45_batt_inverter",
            "input object parameter": "P_Out"
        }
    ]
}

```