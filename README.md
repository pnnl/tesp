# Transactive Energy Simulation Platform (TESP)

Copyright (c) 2017-2023 Battelle Memorial Institute

Documentation: http://tesp.readthedocs.io

License: https://github.com/pnnl/tesp/blob/main/LICENSE

TESP provides a set of simulation tools and example implementations of transactive systems to provide a means of more easily developing and evaluating transactive systems. TESP utilizes the HELICS co-simulation framework to enable coordination between a number of simulation tools: GridLAB-D, EnergyPlus v9.3, AMES/PSST, PYPOWER and ns-3 (optimized build with logging enabled). TESP comes with several test cases, including the NIST TE Challenge 2, the SGIP use case 1, and an 8-bus test system for ERCOT. There are examples of the double-auction
real-time market in real-time and day-ahead modes, and a transactive consensus mechanism for large buildings. The intended use case for TESP is to focus on the development and testing
of transactive control agents, without having to build up a large system simulation infrastructure. There are sample agents provided in Python 3.6+, Java 11+, and C/C++.

TESP runs natively on Linux and can be installed by following a simple process [detailed in the documentation](https://tesp.readthedocs.io/en/latest/Installing_Building_TESP.html). The rest of the documentation can be found at [TESP's ReadTheDocs site](https://tesp.readthedocs.io/en/latest/index.html).



Change log:

* v0.1.2  Patch for tape shield / concentric neutral cables with separate neutral conductor.
* v0.3.0  Refactored agent classes for DSO+T study.
* v0.9.5  HELICS, MATPOWER/MOST, ERCOT and E+ 9.3 examples.
* v1.0.0  There are examples of the double-auction real-time market in real-time and day-ahead modes, and a transactive consensus mechanism for large buildings. The intended use case for TESP is to focus on the development and testing of transactive control agents, without having to build up a large system simulation infrastructure. There are sample agents provided in Python 3.6+, Java 11+, and C/C++.
* v1.1.1  Updated installation method and documentation. Patches for SGIP1, consensus mechanism, standalone house generator. Updated examples from Helic2.8 to Helics3.0. Added DSO Stub case for agent testing.
* v1.1.3  Updated some documentation and build patches.
* v1.1.4  Updates to auto testing and minors bug fixes for Comm cases using HELICS3.0.
* v1.1.5  Updates to auto testing and minors bug fixes for install and a better loadshed example.
* v1.2.0  Updates to auto testing and minors bug fixes. Version changes for HELICS 3.3, GridLAB-D 5.0. Reorganize environment and updated documentation. Add more loadshed N3 examples.
* v1.2.1  Fixed python shell files, fixed complex python to use helics complex.
* v1.2.2  Fixed the installation for Ubuntu 22.04.
* v1.3.0  Refactor the TESP PyPI api. Upgrade all models(GridLAB-D, EnergyPlus, NS3) to work with HELICS 3.4. Add modifier.py for GridLAB-D models.
* v1.3.2  Updated model and modifier for GridLAB-D models, added readme for GLM modifier and Store examples.
* v1.3.3  Add tesp\_component download in tesp\_support pypi, change directory structure. Add dockerfile for each module getting ready for dockerize COSU Simulations
* v1.3.5  Minor changes and bugs fixes
* v1.3.6  Updated versions for grid applications GridLAB-D and HELICS, new tools to modify GLM files and RECS implementation for GLM residential and commercial feeder





\########################################################################################################################################################################################################################################



\# Python Environment Setup – Rate Scenario Subscription Branch



This document describes the Python environment used for developing and executing the TESP rate scenario subscription and options-based analysis codes.



\## 1. Development Environment



| Component | Version / Configuration |

|---|---|

| Repository | PNNL TESP |

| Branch | rate\_scenario\_subscription |

| Operating System | Windows |

| Python | 3.10.20 |

| Environment Manager | Python venv |

| Package Manager | pip |



\## 2. Environment Specification Files



The following files are provided in the repository root:



\- `requirements.txt`: Installed Python packages with pinned versions.

\- `python\_version.txt`: Python version used for development.

\- `installed\_packages.txt`: Human-readable package inventory.



\## 3. Clone the Repository



```cmd

git clone -b rate\_scenario\_subscription --single-branch https://github.com/pnnl/tesp.git

cd tesp

```



\## 4. Prerequisites



Install Python 3.10. Verify the installation:



```cmd

py -3.10 --version

```



The development environment was tested using Python 3.10.20.



\## 5. Create a Virtual Environment



From the repository root:



```cmd

py -3.10 -m venv tesp\_env

```



\## 6. Activate the Environment



Windows Command Prompt:



```cmd

tesp\_env\\Scripts\\activate.bat

```



Windows PowerShell:



```powershell

.\\tesp\_env\\Scripts\\Activate.ps1

```



\## 7. Install Dependencies



Upgrade pip:



```cmd

python -m pip install --upgrade pip

```



Install the required packages:



```cmd

python -m pip install -r requirements.txt

```



\## 8. Verify Installation



```cmd

python --version

python -m pip list

python -m pip check

```



The original development environment returned:



```text

No broken requirements found.

```



\## 9. Execute Python Scripts



After activating the environment:



```cmd

tesp\_env\\Scripts\\python.exe examples/analysis/dsot/code/run\_annual\_postprocessing.py

```

