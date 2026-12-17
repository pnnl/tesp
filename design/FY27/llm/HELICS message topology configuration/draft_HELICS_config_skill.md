---
name: helics-message-topology-config
description: Defines the process of taking a federation definition and the HELICS inputs and outputs for each federate to generate the helics_config.json needed for each federate.
---

# HELICS Message Topology Configuration Generation

## Purpose
This skill is used to create all the necessary configuration files for instantiating a HELICS federation. These configuration files are necessary to define the behavior of each federate in the federation and the message-passing between them.

## When to use
This skill is used when the user requests the creation of helics_config.json files for one or more federates. Generally all of these files will be created as part of a single process.

## Instructions
1. **Get the federation message-passing topology** - If the user provides or points to a federation definition file in the prompt, use it. If one is not provided, prompt the user to provide it. Please also check if there is an MCP call that can provide this definition. This definition is essential; without it, the configuration process must stop. This definition shows the expected message-passing that will occur between federates. 

2. **Get federate interface definitions** - Each federate has its own definition of the interfaces it provides and the user will need to indicate where these definitions are and how to identify them. The definitions may also be available via MCP calls so look there as well. If the user does not provide this information and the federate interface definitions cannot be found, please prompt the user for them.

3. **Match federate interfaces based on message-passing topology** - Confirm that the interfaces called out in the 

The message-passing topology defined in the previous step defines federates by groups. All members of the group are identical in structure but each instance of the group will have unique connections.

4 **Verify connections** - Make sure the units and data from the input side and the output side are matching. That is, the sending federate and the receiving federate should agree on the data type and units. There may be slight differences in how users capitalize the units and data types and the validation should be tolerant of such differences. Any connection that cannot be verified to be valid needs to result in an error message to the user.

5. **Generate HELICS configuration files** - 

## Rules and constraints
Requirements, boundaries, or things to avoid.

## Examples


## Resources
Links or paths to supporting files, scripts, or references.