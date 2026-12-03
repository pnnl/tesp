# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
# file: do.py
"""Distribution System Owner/Operator (DO) for the redesigned DSO.

The DO is the "wires company". The DO is responsible for the maintenance and 
 operation of the physical infrastructure of the distribution system; the DO can 
 be thought of as the "wires company". They are responsible for repairs in cases 
 of emergencies, regular maintenance and upgrades, and maintaining an electrical 
 model of the system that accurately (enough) replicates the physics of its
 operation. Ideally, activities of the market operator (MO) and load-serving 
 entity (LSE) would be validated by the DO to ensure that they are physically 
 viable and do not compromise the safety of the distribution system. The DO also 
 collects and maintains all the data on the physical state of the system (e.g. 
 customer meter readings, voltage management equipment state, substation 
 equipment state.) It owns the physical distribution system and its data:

- measurements: substation load, industrial load and customer (billing) meters,
- the physical limits of the system: substation capacity and loading limit,
- the cost the physical system adds to energy delivery: transformer aging
  (total owning cost) or a congestion ramp above capacity,
- a check of market schedules against those limits.

The DO doesn't trade. The load-serving entity (``lse.py``) adds the DO's
network price adder to its supply curve, and the market operator
(``mo.py``) clears against that curve.

Where the DSO+T functionality came from:

=======================================  ===========================================
DSO+T                                    Here
=======================================  ===========================================
``DSOMarket.set_total_load``,            ``DistributionSystemOperator.set_substation_load``
``set_ref_load``
``DSOMarket.set_ind_load``               ``DistributionSystemOperator.set_industrial_load``
``gld_load`` rolling list in             ``sample_substation_load``,
``substation.py``                        ``substation_load_mean_kw``
``site_agent`` meters / ``site_da_*``    ``register_meter``, ``read_meter``, ``meters``
``RetailMarket.Q_max``, ``maxPuLoading``  ``capacity_kw``, ``max_pu_loading``
``RetailMarket.TOC_dict``,               ``TransformerParameters``,
``DSOMarket.generate_TOC``               ``owning_cost_per_hour``
``DSOMarket.supply_curve`` (TOC adder),  ``network_price_adder``
congestion ramp (``FeederCongPrice``)
``DSOMarket.Feqa_T``                     ``aging_factor_per_hour``
scale = customers * mix / GLD homes      ``PopulationModel``
=======================================  ===========================================

Differences from DSO+T, on purpose:

- Transformer owning cost is evaluated at the exact per-unit loading of each
  supply curve point. DSO+T paired the cost at loading (i+1)/n with the
  loading i/n, shifting the adder by one sample.
- The transformer adder is forced to be non-decreasing. The DSO+T average
  cost (cost per hour / delivered kW) dips slightly at very light load
  (below ~0.2 pu, by ~1e-4 $/kWh with the DSO+T parameters). Optionally
  (``transformer_pricing='marginal'``) the adder is the marginal owning cost
  instead, which is the economically consistent supply price but roughly
  10x the average near rated load.
- Capacity is a fixed physical limit. DSO+T grew ``DSO_Q_max`` whenever a bid
  exceeded it so the sampled wholesale curve still covered the bid; the LSE
  now evaluates its wholesale curve analytically, so that isn't needed.
- The congestion ramp always applies above capacity. DSO+T added it only when
  the trial-cleared quantity already exceeded capacity.

Units: power in kW, energy in kWh, prices in $/kWh unless noted.
"""
from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass
from typing import Any, Dict, Iterable, Mapping, Optional

import numpy as np

from tesp_support.api.parse_helpers import parse_kw

__all__ = [
    "TransformerParameters", "PopulationModel", "Meter", "CapacityCheck",
    "DistributionSystemOperator",
]

logger = logging.getLogger(__name__)

_TOL = 1e-9


# ============================================================== transformer aging
@dataclass(frozen=True)
class TransformerParameters:
    """Substation transformer thermal and economic parameters.

    Field names are descriptive; the DSO+T ``TOC_dict`` key for each is given
    in the comment and used by ``from_toc_dict``.
    """
    rated_power_w: float               # P_Rated
    purchase_cost: float               # BP [$]
    no_load_loss_cost: float           # toc_A [$/W]
    load_loss_cost: float              # toc_B [$/W]
    no_load_loss_pct: float            # NLL_rate [%]
    load_loss_pct: float               # LL_rate [%]
    base_life_years: float             # Base_Year
    ambient_temp_c: float              # Tamb
    top_oil_rise_c: float              # delta_T_TOR
    avg_winding_rise_c: float          # delta_T_ave_wind_R
    initial_top_oil_rise_c: float      # delta_T_TO_init
    initial_winding_rise_c: float      # delta_T_W_init
    oil_time_constant_min: float       # TOU_TOR
    winding_time_constant_min: float   # TOU_GR
    oil_exponent: float                # Oil_n
    winding_exponent: float            # Wind_m
    operating_period_min: int = 1440   # OperatingPeriod

    _TOC_KEYS = {
        "rated_power_w": "P_Rated", "purchase_cost": "BP",
        "no_load_loss_cost": "toc_A", "load_loss_cost": "toc_B",
        "no_load_loss_pct": "NLL_rate", "load_loss_pct": "LL_rate",
        "base_life_years": "Base_Year", "ambient_temp_c": "Tamb",
        "top_oil_rise_c": "delta_T_TOR", "avg_winding_rise_c": "delta_T_ave_wind_R",
        "initial_top_oil_rise_c": "delta_T_TO_init", "initial_winding_rise_c": "delta_T_W_init",
        "oil_time_constant_min": "TOU_TOR", "winding_time_constant_min": "TOU_GR",
        "oil_exponent": "Oil_n", "winding_exponent": "Wind_m",
        "operating_period_min": "OperatingPeriod",
    }

    @classmethod
    def from_toc_dict(cls, toc: Mapping[str, Any]) -> "TransformerParameters":
        """Builds the parameters from a DSO+T retail-market configuration
        (or its ``TOC_dict``). ``timeStep`` and ``Sec_V`` are not needed: the
        DSO+T average is uniform in time and the rated current cancels out."""
        return cls(**{name: toc[key] for name, key in cls._TOC_KEYS.items()})

    def total_owning_cost(self) -> float:
        """TOC = purchase cost + A * no-load losses + B * load losses [$]."""
        p_nll = self.rated_power_w * self.no_load_loss_pct / 100.0
        p_ll = self.rated_power_w * self.load_loss_pct / 100.0
        return self.purchase_cost + self.no_load_loss_cost * p_nll + self.load_loss_cost * p_ll

    def aging_factor(self, pu_loading: np.ndarray | float) -> np.ndarray:
        """Equivalent aging acceleration factor F_EQA [per day] at constant
        per-unit loading, averaged over the operating period.

        Hot-spot temperature follows the top-oil and winding rise model in
        ``DSOMarket.generate_TOC`` (IEEE C57.91 style): exponential approach
        from the initial rises to the steady-state rises at this loading.
        """
        pu = np.atleast_1d(np.asarray(pu_loading, dtype=float))[:, None]
        t = np.arange(self.operating_period_min, dtype=float)[None, :]   # minutes
        p_nll = self.rated_power_w * self.no_load_loss_pct / 100.0
        p_ll = self.rated_power_w * self.load_loss_pct / 100.0
        r = p_ll / p_nll
        winding_rise_rated = (self.avg_winding_rise_c + 15.0) - self.top_oil_rise_c

        top_oil_ss = self.top_oil_rise_c * (((pu ** 2) * r + 1.0) / (r + 1.0)) ** self.oil_exponent
        winding_ss = winding_rise_rated * pu ** (2.0 * self.winding_exponent)
        top_oil = ((top_oil_ss - self.initial_top_oil_rise_c) * (1.0 - np.exp(-t / self.oil_time_constant_min))
                   + self.initial_top_oil_rise_c)
        winding = ((winding_ss - self.initial_winding_rise_c) * (1.0 - np.exp(-t / self.winding_time_constant_min))
                   + self.initial_winding_rise_c)
        hot_spot = self.ambient_temp_c + top_oil + winding
        f_aa = np.exp(15000.0 / (110.0 + 273.0) - 15000.0 / (hot_spot + 273.0))
        return f_aa.mean(axis=1)

    def owning_cost_per_hour(self, pu_loading: np.ndarray | float) -> np.ndarray:
        """Transformer owning cost amortized over its projected life at this
        loading [$/h]: TOC / life, with life = base_life_years / F_EQA."""
        life_years = self.base_life_years / self.aging_factor(pu_loading)
        return self.total_owning_cost() / (life_years * 365.0 * 24.0)


# ============================================================== population scaling
@dataclass(frozen=True)
class PopulationModel:
    """Scaling between the customers modeled in GridLAB-D and the full DSO.

    Simulation scaffolding, not a real DO function: it exists because only a
    sample of homes is simulated. Each modeled home stands for ``scale``
    real customers. The market operator applies it as the weight of each
    modeled participant's bid. Without feeders (``number_of_modeled_homes``
    near 0) the DSO runs from a reference load profile and the scale is 1.
    """
    number_of_customers: float
    residential_fraction: float
    number_of_modeled_homes: float

    @classmethod
    def from_dso_config(cls, dso_config: Mapping[str, Any]) -> "PopulationModel":
        """From a DSO+T ``DSO_<n>`` market configuration."""
        return cls(float(dso_config["number_of_customers"]),
                   float(dso_config["RCI_customer_count_mix"]["residential"]),
                   float(dso_config["number_of_gld_homes"]))

    @property
    def has_feeders(self) -> bool:
        """False in reference-load mode (no GridLAB-D feeders)."""
        return self.number_of_modeled_homes > 0.1

    @property
    def scale(self) -> float:
        """Real customers represented by each modeled home."""
        if not self.has_feeders:
            return 1.0
        return self.number_of_customers * self.residential_fraction / self.number_of_modeled_homes

    def to_modeled(self, total_kw: float, unscaled_kw: float = 0.0) -> float:
        """Converts a full-DSO quantity back to modeled-home scale, after
        removing load that was never scaled (e.g. industrial load)."""
        return (total_kw - unscaled_kw) / self.scale


# ============================================================== meters
@dataclass
class Meter:
    """A customer billing meter.

    Attributes:
        meter_id: GridLAB-D billing meter name.
        participating: True if the customer takes part in the retail market.
        last_kw: Latest power reading [kW].
        energy_kwh: Energy accumulated since the last ``reset_energy``.
    """
    meter_id: str
    participating: bool = False
    last_kw: float = 0.0
    energy_kwh: float = 0.0


@dataclass(frozen=True)
class CapacityCheck:
    """Result of checking a quantity against the substation limits."""
    quantity_kw: float
    capacity_kw: float
    headroom_kw: float      # capacity - quantity (negative when congested)
    congested: bool         # quantity above capacity
    within_limit: bool      # quantity at or below the loading limit


# ============================================================== DO
class DistributionSystemOperator:
    """Distribution System Owner/Operator (DO).

    Args:
        name: Identifier (e.g. the substation name).
        capacity_kw: Substation capacity [kW] (DSO+T retail ``Q_max``).
        max_pu_loading: Highest loading the supply curve may extend to, as a
            multiple of capacity (DSO+T ``maxPuLoading``).
        population: Modeled-to-real customer scaling.
        transformer: Transformer parameters; needed when
            ``transformer_degradation`` is True.
        transformer_degradation: True prices transformer aging into the
            network adder; False uses the congestion ramp.
        transformer_pricing: 'average' (DSO+T) prices delivered energy at
            the owning cost per hour divided by the load; 'marginal' at the
            extra owning cost per extra kW.
        congestion_price: Congestion ramp slope above capacity [$/kWh per kW]
            (DSO+T ``FeederCongPrice``).
        load_window: Number of RT samples in the rolling substation-load mean.
            DSO+T kept 11 (it dropped the oldest sample on reaching 12).

    Attributes:
        substation_load_kw: Latest measured substation load [kW].
        industrial_load_kw: Latest measured industrial load [kW].
        meters: Billing meters by id.
    """

    def __init__(self,
                 name: str,
                 capacity_kw: float,
                 *,
                 max_pu_loading: float = 1.5,
                 population: Optional[PopulationModel] = None,
                 transformer: Optional[TransformerParameters] = None,
                 transformer_degradation: bool = False,
                 transformer_pricing: str = "average",
                 congestion_price: float = 1e-7,
                 load_window: int = 11):
        if capacity_kw <= 0.0:
            raise ValueError(f"capacity_kw must be > 0, got {capacity_kw}")
        if max_pu_loading < 1.0:
            raise ValueError(f"max_pu_loading must be >= 1, got {max_pu_loading}")
        if transformer_degradation and transformer is None:
            raise ValueError("transformer_degradation needs transformer parameters")
        if transformer_pricing not in ("average", "marginal"):
            raise ValueError(f"transformer_pricing must be 'average' or 'marginal', got {transformer_pricing!r}")
        self.name = name
        self._capacity_kw = float(capacity_kw)
        self.max_pu_loading = float(max_pu_loading)
        self.population = population or PopulationModel(1.0, 1.0, 1.0)
        self.transformer = transformer
        self.transformer_degradation = transformer_degradation
        self.transformer_pricing = transformer_pricing
        self.congestion_price = float(congestion_price)

        self.substation_load_kw = 0.0
        self.industrial_load_kw = 0.0
        self._load_history: deque[float] = deque(maxlen=load_window)
        self.meters: Dict[str, Meter] = {}
        self._toc_table: Optional[tuple[np.ndarray, np.ndarray]] = None

    @classmethod
    def from_dsot_config(cls,
                         name: str,
                         dso_config: Mapping[str, Any],
                         retail_config: Mapping[str, Any],
                         site_agents: Optional[Mapping[str, Mapping[str, Any]]] = None) -> "DistributionSystemOperator":
        """Builds a DO from the DSO+T agent dictionary.

        Optional DSO keys not in DSO+T: ``transformer_pricing`` ('average',
        the default, or 'marginal') and ``congestion_price`` (defaults to the
        DSO+T ``FeederCongPrice`` of 1e-7 $/kWh per kW).

        Args:
            name: Identifier.
            dso_config: ``config['markets']['DSO_<n>']``.
            retail_config: ``config['markets']['Retail_<n>']``.
            site_agents: ``config['site_agent']`` (meter -> {'participating': bool}).
        """
        degradation = bool(dso_config.get("transformer_degradation", False))
        transformer = TransformerParameters.from_toc_dict(retail_config) if "P_Rated" in retail_config else None
        do = cls(name, float(retail_config["Q_max"]),
                 max_pu_loading=float(retail_config.get("maxPuLoading", 1.5)),
                 population=PopulationModel.from_dso_config(dso_config),
                 transformer=transformer,
                 transformer_degradation=degradation,
                 transformer_pricing=str(dso_config.get("transformer_pricing", "average")),
                 congestion_price=float(dso_config.get("congestion_price", 1e-7)))
        for meter_id, site in (site_agents or {}).items():
            do.register_meter(meter_id, bool(site.get("participating", False)))
        return do

    # ---- capacity ----------------------------------------------------------
    @property
    def capacity_kw(self) -> float:
        """Substation capacity [kW]."""
        return self._capacity_kw

    def set_capacity(self, capacity_kw: float) -> None:
        """Changes the substation capacity. DSO+T did this daily in
        reference-load mode (capacity = peak of the reference forecast)."""
        if capacity_kw <= 0.0:
            raise ValueError(f"capacity_kw must be > 0, got {capacity_kw}")
        self._capacity_kw = float(capacity_kw)
        self._toc_table = None

    @property
    def supply_limit_kw(self) -> float:
        """Highest quantity the system can deliver [kW] (capacity * max_pu_loading)."""
        return self._capacity_kw * self.max_pu_loading

    def check_capacity(self, quantity_kw: float) -> CapacityCheck:
        """Checks one quantity against capacity and the loading limit."""
        q = float(quantity_kw)
        return CapacityCheck(q, self._capacity_kw, self._capacity_kw - q,
                             congested=q > self._capacity_kw + _TOL,
                             within_limit=q <= self.supply_limit_kw + _TOL)

    def validate_schedule(self, quantities_kw: Iterable[float]) -> list[CapacityCheck]:
        """Checks a cleared or planned schedule (e.g. a DA window) against the
        substation limits. This is the hook for DO validation of market
        results; it doesn't yet run a power flow."""
        checks = [self.check_capacity(q) for q in quantities_kw]
        for i, c in enumerate(checks):
            if not c.within_limit:
                logger.warning("%s: interval %d schedules %.1f kW, above the %.1f kW loading limit",
                               self.name, i, c.quantity_kw, self.supply_limit_kw)
        return checks

    # ---- network cost --------------------------------------------------------
    def network_price_adder(self, quantities_kw: np.ndarray | Iterable[float]) -> np.ndarray:
        """Price the physical system adds at each delivered quantity [$/kWh].

        - Transformer degradation: the transformer owning cost per kWh at the
          loading q / capacity, either the average (owning cost per hour /
          delivered kW, DSO+T) or the marginal cost (see ``transformer_pricing``).
          Zero at zero load, as in DSO+T.
        - Otherwise: a congestion ramp, ``congestion_price * (q - capacity)``
          above capacity and zero below.
        """
        q = np.asarray(quantities_kw, dtype=float)
        if self.transformer_degradation:
            pu_grid, rate_grid = self._owning_cost_table()
            return np.interp(np.clip(q / self._capacity_kw, 0.0, None), pu_grid, rate_grid)
        return self.congestion_price * np.clip(q - self._capacity_kw, 0.0, None)

    def owning_cost_per_hour(self, quantity_kw: np.ndarray | float) -> np.ndarray:
        """Transformer owning cost at this load [$/h] (DSO+T ``generate_TOC``)."""
        if self.transformer is None:
            raise RuntimeError(f"{self.name}: no transformer parameters")
        return self.transformer.owning_cost_per_hour(np.asarray(quantity_kw, dtype=float) / self._capacity_kw)

    def aging_factor_per_hour(self, quantity_kw: np.ndarray | float) -> np.ndarray:
        """Equivalent transformer aging per hour at this load (DSO+T ``Feqa_T``)."""
        if self.transformer is None:
            raise RuntimeError(f"{self.name}: no transformer parameters")
        return self.transformer.aging_factor(np.asarray(quantity_kw, dtype=float) / self._capacity_kw) / 24.0

    def _owning_cost_table(self, n: int = 1001) -> tuple[np.ndarray, np.ndarray]:
        # The aging model integrates a whole operating period per loading level,
        # so it's tabulated once over [0, max_pu_loading] and interpolated.
        if self._toc_table is None:
            pu = np.linspace(0.0, self.max_pu_loading, n)
            cost_per_hour = self.transformer.owning_cost_per_hour(pu)
            if self.transformer_pricing == "marginal":
                rate = np.gradient(cost_per_hour, pu * self._capacity_kw)   # $/h per kW = $/kWh
            else:
                rate = np.zeros(n)
                rate[1:] = cost_per_hour[1:] / (pu[1:] * self._capacity_kw)
            # a supply curve must not decrease (see the module notes)
            self._toc_table = (pu, np.maximum.accumulate(np.clip(rate, 0.0, None)))
        return self._toc_table

    # ---- measurements (HELICS subscription callbacks) ----------------------
    def set_substation_load(self, value: str | float) -> None:
        """Measured substation load (GridLAB-D ``gld_load``, or the reference
        load player in reference-load mode). Strings are parsed to kW."""
        self.substation_load_kw = parse_kw(value) if isinstance(value, str) else float(value)

    def set_industrial_load(self, value: str | float) -> None:
        """Measured industrial load (industrial load player). Strings are parsed to kW."""
        self.industrial_load_kw = parse_kw(value) if isinstance(value, str) else float(value)

    def sample_substation_load(self) -> float:
        """Adds the latest substation load to the rolling window and returns
        the window mean [kW]. Call once per RT interval (DSO+T sampled at each
        RT bid). In reference-load mode 0 is recorded, as in DSO+T."""
        self._load_history.append(self.substation_load_kw if self.population.has_feeders else 0.0)
        return self.substation_load_mean_kw

    @property
    def substation_load_mean_kw(self) -> float:
        """Mean of the rolling substation-load window [kW] (modeled scale)."""
        return float(np.mean(self._load_history)) if self._load_history else 0.0

    @property
    def load_sample_count(self) -> int:
        """Number of samples in the rolling substation-load window."""
        return len(self._load_history)

    # ---- meters ------------------------------------------------------------
    def register_meter(self, meter_id: str, participating: bool = False) -> Meter:
        """Adds a billing meter (DSO+T ``site_agent``)."""
        meter = self.meters.setdefault(meter_id, Meter(meter_id))
        meter.participating = participating
        return meter

    def read_meter(self, meter_id: str, kw: float, hours: float = 0.0) -> None:
        """Records a meter reading and accumulates its energy over ``hours``."""
        meter = self.meters[meter_id]
        meter.last_kw = float(kw)
        meter.energy_kwh += float(kw) * hours

    def reset_energy(self) -> Dict[str, float]:
        """Returns accumulated energy by meter [kWh] and starts a new period."""
        energy = {m.meter_id: m.energy_kwh for m in self.meters.values()}
        for m in self.meters.values():
            m.energy_kwh = 0.0
        return energy

    def participating_meters(self) -> list[str]:
        return [m.meter_id for m in self.meters.values() if m.participating]

    def __repr__(self) -> str:
        return (f"DistributionSystemOperator({self.name!r}, capacity_kw={self._capacity_kw:.1f}, "
                f"meters={len(self.meters)}, degradation={self.transformer_degradation})")
