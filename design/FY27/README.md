# FY27 Architecture and Design

**Author: Trevor Hardy**

**Last Updated: 17 Dec 2026**


## Architecture and Design Work in FY27
Consider this something of a guide for the `design/FY27` folder. 

The collective thinking of the TESP team on this has an is evolving and this document may be out of date. Nevertheless, there is value in getting capturing where we are at with a snapshot of the architecture and design work underway (and hopefully nearing completion).

Generally, the content that goes into the design folder is reflective of thinking at various points in time and by various team members. As of this writing, very little of it is definitive; as we refine the architecture and design, disregarded ideas will be culled and it will more and more reflect actual design decisions. Which is to say, reader beware and evaluate multiple documents in this folder to understand the context and discern where the design is actually headed.


### General
- ["FY27 Development Plans"](https://github.com/pnnl/tesp/blob/v2/design/FY27/FY27%20Development%20Plans.md) outlines the planned work in FY27 and serves as the roadmap for this year.
- ["FY27_Demonstration_sd"](https://github.com/pnnl/tesp/blob/v2/design/FY27/FY27_Demonstration_sd.plantuml) is a PlantUML sequence diagram that shows the expected high-level sequence of operations for the demonstration analysis in FY27 that Trevor made early in FY27 (and may or may not reflect the current thinking).
- ["NathansHumanDrawings"](https://github.com/pnnl/tesp/blob/v2/design/FY27/NathansHumanDrawings.drawio) are DrawIO files showing some of his musings on how the architecture will be composed
- ["Nathan's high-level diagrams"](https://github.com/pnnl/tesp/tree/v2/design/FY27/Nathan's%20high-level%20diagrams) defines his understanding of the architecture and design for the analysis in FY27.

### Agents
- [`design/FY26`](https://github.com/pnnl/tesp/tree/v2/design/FY26) is the foundation of the work in FY27. For FY27, we realized that Nathan's implementation from the stubs Trevor created in FY26 didn't work from any abstractions called out in that architecture. This has been corrected and an "abstractions" folder now appears in "src".

### LLM
- ["FY27 GridLAB-D Modeling via LLM Agents"](https://github.com/pnnl/tesp/blob/v2/design/FY27/FY27%20GridLAB-D%20Modeling%20via%20LLM%20Agents.md) is Trevor's proposed strategy for how to use LLMs to handle the co-simulation configuration process.
    - ["mapping test with model"](https://github.com/pnnl/tesp/tree/v2/design/FY27/llm/HELICS%20message%20topology%20configuration) Is a proof-of-concept that implements a [set of skills and resources (in the "skills" folder)]((https://github.com/pnnl/tesp/tree/v2/design/FY27/llm/skills)) used to define the connections between an agent and GridLAB-D. It includes all the necessary SKILL.md files and resources to help a coding agent correctly perform the configuration. Also included [is a report](https://github.com/pnnl/tesp/blob/v2/design/FY27/llm/HELICS%20message%20topology%20configuration/mapping%20test%20with%20model/Connection-Creation%20Test%20Results.md) on running this proof-of-concept showing good success with this method. [The "skills" folder"] contains the skills used 
    - ["simple test"](https://github.com/pnnl/tesp/tree/v2/design/FY27/llm/HELICS%20message%20topology%20configuration/simple%20test) is a very early test in seeing of the LLM could do configuration. It was successful and documented in ["interface connection test"](https://github.com/pnnl/tesp/blob/v2/design/FY27/llm/HELICS%20message%20topology%20configuration/simple%20test/interface%20connection%20test.md).
- ["Cosimulation Construction Process"](https://github.com/pnnl/tesp/blob/v2/design/FY27/llm/Cosimulation%20Construction%20Process.md) defines the general flow for using LLMs for configuration (incomplete at the time of this writing).
- ["FY27 Model Population Strategy"](https://github.com/pnnl/tesp/blob/v2/design/FY27/llm/GLD%20Model%20Population%20Strategies.md) defines a model population strategy that relies on LLM skills and/or MCP servers. 

### System Operator (DSO and TSO)
- ["README"](https://github.com/pnnl/tesp/blob/v2/design/FY27/so/README.md) defines the general scope for the system operator work.
- ["sequence_stubs_and_simple_power_systems"](https://github.com/pnnl/tesp/blob/v2/design/FY27/so/sequence_stubs_and_simple_power_systems.plantuml) is a PlantUML diagram showing an early proposal for how the TSO and DSO will operate for the FY27 analysis.

### Data Service
- README defines the proposed structure; no further development at this time.

### Execution
- "class_execution_cd" is a proposed but not reviewed class diagram for how to manage executions.

### Mechanism Design
- "Classes for Design and Debugging" is an early proposal for how to design transactive mechanisms that has not been reviewed

### TENT Coordination
Late in FY26 it appeared that TESP and TENT would be working towards merging codebases. The files in this folder are the outcome of those conversations. As of this writing, the plans to merge are on hold while TENT figures out it's future.


## Conclusions and Decisions for FY27 Work

1. **The FY26 architecture is sufficient for the FY27 agents.** - This is the biggest conclusion we've reach and has the longest-term impact. Given the simplicity of the FY27 analysis, the FY26 agent architecture is sufficient. Most of the complexity of the agent will not be used (e.g. flexibility ledger, optimizer, command arbiter) as they are not needed. As the complexity of the analysis in future years increase (i.e. multiple markets, markets with forecasts), we expect to utilize these functionalities and more rigorously evaluate the agent architecture. For FY27, though, there are no obvious signs of trouble and thus we will continue down the path of utilizing that architecture.

2. **LLM-based configuration is viable.** - The simple example Trevor did in the `design/FY27/llm/HELICS message topology configuration/mapping test with model` has sufficiently demonstrated that it is possible to program via prose by defining agent skills files where the agent takes on the work of matching inputs and outputs by leveraging the defined semantics for each. For FY27 we are likely not using any external simulator and thus will be writing the interface definitions for each of the components by hand and expect the proof-of-concept skills Trevor put together to be entirely sufficient. Time and budget permitting, we may put more rigorous effort into developing support for GridLAB-D as this is anticipated to continue to be an essential tool in TESP for the foreseeable future and automating its configuration.

3. **CoSim Toolbox (CST) will be used for implementing all our federates.** - CST still looks to be the best way to implement new federates and this will be the first chance for the TESP team to get their feet wet with this package. We will start out FY27 utilizing the local file capabilities rather than databases, though, schedule and budget permitting, converting them to using the metadata and data-collection database will be undertaken.

4. **PySO will work for the FY27 analysis** - PySO provides a lot of functionality and just as with the agent architecture, in FY27 we will be ignoring most of it. There may need to be some modifications made to PySO but given this is a PNNL tool, we don't expect getting these changes accepted will be complicated.