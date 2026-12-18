# FY25 TESP Redesign Efforts

**Author: Trevor Hardy**

**Last Updated: Dec 17, 2026**

To begin thinking about how TESP should be structured I (Trevor), began developing a proposed software architecture focused on the agents and the DSO. This document serves as a guide to these efforts

## Agent Redesign
Rather than walking through these documents individually, I think it would be better served to offer commentary and context from my perspective in FY27Q1 on what I started putting together almost two years ago.

1. **I am conflicted about the class hierarchy I put together.** The proposed hierarchy is complex, deep and creates some nice separation of concerns. It is also probably overkill and would not be fun to use to actually implement. I don't propose that it should be used in the future but it does show the challenges of trying to get this right.
2. **Doing the work of restructuring the HVAC agent was very worthwhile.** Not only did I learn how the agents in DSO+T work, I think the classes and methods that were used are more right than wrong. It is definitely headed in the right direction and helps demonstrate the value of the agent having a model of the device it is managing; this is essential when participating in markets like day-ahead energy where a forecast of the future state is needed. I think some of the structure of the HVAC agent will be useful going forward.
3. **Good agents are complex.** This is even more apparent in FY27 with the agent architecture being proposed now but it was apparent in FY25 that even the interactions between the real-time and day-ahead markets, the information that is needed to effectively bid into the day-ahead market, and the internal optimization necessary to form said bid. The initial transactive controller in GridLAB-D for real-time energy with an HVAC is so much simpler than what is required for day-ahead across HVAC, water heaters, and batteries. 

## DSO Redesign
As in the agent redesign above, I'm going to provide commentary more than explanation of the files

1. **"DSO Redesign.md" and "Redesign Requirements.md" still contain good stuff that should be considered.** They are not architecture and design gold but they are helpful. In Dec FY27, I still like almost everything in "Redesign Requirements". The disaggregation of a DSO into LSE, MO, and DO is a concept that Rob Pratt was bringing in from the DSO architecture world. If DSOs are still headed in this direction, we should still be considering this for our architecture as it will help practitioners more readily adopt TESP. The challenges of making this disaggregation work well also reveal the challenges of making it work well in the real world. That said, this is not the only disaggregation and I don't know if it is general enough to serve its role in the architecture. Different researchers will want to shuffle functionality into different bins and defining these three parts as abstract classes is probably not going to serve us well in the long term.
2. **The sequence diagrams still work for me.** I find the demonstration of how the various DSO components would interact during various system operation stages illuminating and thought provoking even if the specific architecture isn't what we want to use going forward. These show one way to make it work.