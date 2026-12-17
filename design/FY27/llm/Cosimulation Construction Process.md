# Co-simulation Construction Process

**Author: Trevor Hardy**

**Last Updated: 5 Nov 2026**

This document defines a proposed process by which co-simulations in TESP are built. At the completion of the process, there should be a single command or script to run to launch the co-simulation proper.

## Scenario Definition

### Message-Passing Topology

### Message-Passing Timing

### 

## Model Instantiation


## Example Prompt to LLM
Example prompt from user

```text
I would like to run a co-simulation using the federates and the data-passing topology defined in "FY27 Demonstration.json" found by querying the Mongo metadata database at IP 0.0.0.0 for the document "FY27 Demonstration Message-Passing Topology". The message-passing timing I would like to use is in the same database in the document "FY27 Demonstration Message-Passing Timing". For this scenario, I would like there to be 8 DSOs with specific DER characteristics; for each DSO have 20% of the residential customers have rooftop solar, 10% have batteries with all of them participating in the market, 25% have EVs with 10% participating in the market, 50% have electric water heaters with half of those participating in the market 
```